"""The dead sweep: what is certainly history, one call per machine, caps and hygiene."""

from __future__ import annotations

import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.hosts import fleet, inventory, node, sweep
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, Agent, Mark, TmuxLoc
from agentctl_core.testing.agents import FakeTmux, make_context

PERSON = Actor("cli", human=True)
DAY = 86400.0


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = FakeClock()
    tmux = FakeTmux()
    ctx = make_context(tmp_path, tmux=tmux, clock=clock)
    restore = records.use(ctx)
    confs = [HostConf("box1", local=True)]
    calls: list[tuple[str, dict]] = []
    replies: dict[str, object] = {}
    deleted: list[str] = []

    def call(host, op, payload, timeout=20.0):
        if host == "box1":
            return sweep.local_sweep({**payload, "from": "box1"})
        if op == "dump":
            return {"records": []}
        calls.append((host, dict(payload)))
        reply = replies[host]
        if callable(reply):
            reply = reply(payload)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def delete(ref, *, actor):
        deleted.append(ref)
        ctx.store.remove(ref.split("/")[1])

    monkeypatch.setattr(inventory, "hosts", lambda config=None: tuple(confs))
    monkeypatch.setattr(node, "call", call)
    monkeypatch.setattr(agents, "delete", delete, raising=False)
    fleet.forget()

    def dead(ident: str, age: float = 3600, **fields) -> Agent:
        fields = {"state": "dead", "state_since": iso(clock.now() - age), **fields}
        return ctx.store.create(Agent(key=f"claude-{ident}", host="box1", kind="claude", **fields))

    yield SimpleNamespace(
        ctx=ctx,
        clock=clock,
        tmux=tmux,
        confs=confs,
        calls=calls,
        replies=replies,
        deleted=deleted,
        dead=dead,
    )
    fleet.forget()
    restore()


def item(host: str, name: str, **fields) -> dict:
    return {"ref": f"{host}/claude-{name}", **fields}


OLD = iso(1_000_000.0)


@pytest.mark.parametrize(
    ("fields", "alive", "why"),
    [
        ({"state": "idle"}, {}, "alive"),
        ({"parent": "claude-p"}, {}, "subagent"),
        ({"pinned": True}, {}, "pinned"),
        ({"mark": Mark("done", OLD, "idle", OLD)}, {}, "marked"),
        ({}, {"pane_alive": True}, "pane alive"),
        ({}, {"pid_alive": True}, "process alive"),
        ({"state_since": iso(10_000.0 - 599)}, {}, "changed recently"),
        ({"state_since": ""}, {}, "changed recently"),
        ({"state_since": iso(10_000.0 - 600)}, {}, ""),
    ],
)
def test_eligibility_table(fields, alive, why) -> None:
    base = Agent(key="claude-a", host="box1", kind="claude", state="dead", state_since=iso(5000.0))
    rec = replace(base, **fields)
    seen = {"pane_alive": False, "pid_alive": False, **alive}
    assert sweep.eligible(rec, now=10_000.0, **seen) == (not why, why)


def test_a_live_pane_keeps_the_record(env) -> None:
    pane = env.tmux.new_window("s", "/", ("claude",), env={}, name="n")
    loc = TmuxLoc(str(env.tmux.socket), env.tmux.server_pid, pane.pane_id)
    env.dead("shown", tmux=loc)
    env.dead("closed", tmux=replace(loc, pane_id="%9"))
    env.dead("restarted", tmux=replace(loc, server_pid=1))
    result = sweep.sweep(actor=PERSON)
    assert [i.ref for i in result.items] == ["box1/claude-closed", "box1/claude-restarted"]


def test_recycled_pid_counts_as_dead(env, tmp_path, monkeypatch) -> None:
    sleep = "import time; time.sleep(60)"
    mine = subprocess.Popen([sys.executable, "-c", sleep])
    other = subprocess.Popen([sys.executable, "-c", sleep])
    # what the processes run, as /proc would show it: the interpreter's own path plays no part
    for pid, cmdline in ((mine.pid, b"/opt/bin/claude\0--resume"), (other.pid, b"/usr/bin/vim")):
        (tmp_path / "proc" / str(pid)).mkdir(parents=True)
        (tmp_path / "proc" / str(pid) / "cmdline").write_bytes(cmdline)
    (tmp_path / "proc" / "self").mkdir()
    monkeypatch.setattr(sweep, "PROC", tmp_path / "proc")
    try:
        env.dead("running", pid=mine.pid)
        env.dead("recycled", pid=other.pid)
        result = sweep.sweep(actor=PERSON)
    finally:
        for process in (mine, other):
            process.kill()
            process.wait()
    assert [i.ref for i in result.items] == ["box1/claude-recycled"]


def test_dry_run_deletes_nothing_and_limit_takes_longest_dead(env) -> None:
    for name, age in (("b", 2000), ("a", 9000), ("c", 700), ("d", 5000)):
        env.dead(name, age, name=name)
    result = sweep.sweep(actor=PERSON, limit=2)
    assert result.dry_run and env.deleted == []
    assert [(i.name, i.deleted) for i in result.items] == [("a", False), ("d", False)]
    result = sweep.sweep(actor=PERSON, dry_run=False, limit=2)
    assert env.deleted == ["box1/claude-a", "box1/claude-d"]
    assert all(i.deleted for i in result.items)
    assert {r.key for r in env.ctx.store.all()} == {"claude-b", "claude-c"}


def test_record_that_came_back_is_kept(env, monkeypatch) -> None:
    env.dead("back")
    fresh = agents.get

    def revived(ref):
        env.ctx.store.set_state("claude-back", "idle", source="hook", event="resume", reviving=True)
        return fresh(ref)

    monkeypatch.setattr(agents, "get", revived)
    result = sweep.sweep(actor=PERSON, dry_run=False)
    assert [(i.deleted, i.code, i.why) for i in result.items] == [(False, "kept", "alive")]
    assert (env.deleted, result.failures) == ([], 0)


def test_failures_capped_per_host(env, monkeypatch) -> None:
    for number in range(25):
        env.dead(f"n{number}", 700 + number)

    def refuse(ref, *, actor):
        raise Refused("human_only", "only a person can do this")

    monkeypatch.setattr(agents, "delete", refuse, raising=False)
    result = sweep.sweep(actor=PERSON, dry_run=False)
    assert (result.failures, len(result.items)) == (20, 20)
    assert {(i.code, i.deleted) for i in result.items} == {("human_only", False)}
    monkeypatch.delattr(agents, "delete")
    assert sweep.sweep(actor=PERSON, dry_run=False).items[0].code == "planned"


def test_one_call_per_host_in_parallel_and_stale_hosts_skipped(env) -> None:
    env.confs += [HostConf("box2", "box2"), HostConf("box3", "box3")]
    env.confs += [
        HostConf("box4", "box4", error="bad entry"),
        HostConf("box5", "box5", mode="agentless"),
    ]
    together = threading.Barrier(2, timeout=10)

    def answer(host, name, since):
        def reply(payload):
            together.wait()  # passes only when both hosts are asked at once
            items = [item(host, name, dead_since=since), item("box1", "forged"), {"bad": 1}]
            return {"items": items, "failures": 0}

        return reply

    env.replies["box2"] = answer("box2", "young", iso(2000.0))
    env.replies["box3"] = answer("box3", "old", iso(1000.0))
    env.dead("mine")
    result = sweep.sweep(actor=PERSON)
    assert [i.ref for i in result.items] == [
        "box3/claude-old",
        "box2/claude-young",
        "box1/claude-mine",
    ]
    assert result.skipped == {"box4": "stale"}
    assert sorted(host for host, _ in env.calls) == ["box2", "box3"]
    assert env.calls[0][1]["actor"]["human"] is True
    assert env.calls[0][1]["limit"] == 60


def test_real_run_shares_the_limit_between_hosts(env) -> None:
    env.confs += [HostConf("box2", "box2"), HostConf("box3", "box3")]
    env.replies["box2"] = {
        "items": [item("box2", "a", deleted=True), item("box2", "b", code="kept")]
    }
    env.replies["box3"] = {"items": [item("box3", "c", deleted=True)], "failures": True}
    env.dead("mine")
    result = sweep.sweep(actor=PERSON, dry_run=False, limit=3)
    assert [(host, p["limit"], p["dry_run"]) for host, p in env.calls] == [
        ("box2", 2, False),
        ("box3", 1, False),
    ]
    assert (sum(i.deleted for i in result.items), len(result.items), result.failures) == (3, 4, 0)
    assert sweep.sweep(actor=PERSON, dry_run=False, hosts=["box2"], limit=1).items


def test_old_version_host_skipped(env) -> None:
    env.confs += [HostConf(f"box{n}", f"box{n}") for n in (2, 3, 4)]
    env.replies["box2"] = Refused("unsupported", "no node op 'sweep'")
    env.replies["box3"] = Refused("host_down", "speaks protocol 0", status="version")
    env.replies["box4"] = Refused("host_down", "cannot be reached", status="unreachable")
    result = sweep.sweep(actor=PERSON)
    assert result.skipped == {"box2": "old version", "box3": "old version", "box4": "down"}


def test_only_spawned_by_filter(env) -> None:
    env.dead("own", spawned_by="box1/claude-boss")
    env.dead("other", spawned_by="box2/claude-boss")
    env.dead("persons")
    result = sweep.sweep(actor=PERSON, only_spawned_by="box1/claude-boss")
    assert [i.ref for i in result.items] == ["box1/claude-own"]


def test_an_unknown_spawner_started_none_of_the_unknown_ones(env) -> None:
    env.dead("theirs", spawned_by="unknown")
    result = sweep.sweep(actor=PERSON, only_spawned_by="unknown")
    assert not result.items
    assert [i.ref for i in sweep.sweep(actor=PERSON).items] == ["box1/claude-theirs"]


def test_named_hosts_only_and_unknown_host(env, monkeypatch) -> None:
    env.confs.append(HostConf("box2", "box2"))
    env.replies["box2"] = {"items": []}
    env.dead("mine")
    assert sweep.sweep(actor=PERSON, hosts=["box2"]).items == ()

    def no_host(name, config=None):
        raise NotFound(f"no host {name!r}")

    monkeypatch.setattr(inventory, "get", no_host)
    with pytest.raises(NotFound):
        sweep.sweep(actor=PERSON, hosts=["box9"])


def test_node_op_defaults_to_a_dry_run(env) -> None:
    env.dead("a")
    answer = sweep.local_sweep({"from": "box2", "limit": "all"})
    assert (answer["dry_run"], len(answer["items"]), env.deleted) == (True, 1, [])


def test_gc_deletes_old_empty_and_very_old_dead_only_and_is_capped(env) -> None:
    env.dead("empty", 2 * DAY)
    env.dead("fresh", DAY / 2)
    env.dead("worked", 2 * DAY, task="build")
    env.dead("asked", 2 * DAY, last_prompt="hi")
    env.dead("ancient", 31 * DAY, task="build")
    env.dead("pinned", 31 * DAY, pinned=True)
    env.dead("idle", 31 * DAY, state="idle")
    env.dead("sub", 31 * DAY, parent="claude-idle")
    first = sweep.gc(now=env.clock.now(), cap=1)
    assert len(first) == 1 and len(sweep.gc(now=env.clock.now())) == 1
    assert sorted(env.deleted) == ["box1/claude-ancient", "box1/claude-empty"]


def test_gc_does_nothing_until_records_can_be_deleted(env, monkeypatch) -> None:
    env.dead("a", 2 * DAY)
    env.dead("b", 2 * DAY)
    monkeypatch.delattr(agents, "delete")
    assert sweep.gc(now=env.clock.now()) == ()
