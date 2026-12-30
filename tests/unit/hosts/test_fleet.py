"""The fleet snapshot: caches, slow and dead hosts, hostile answers and the revision."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import agentless, fleet, inventory, node, route, sweep
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Actor, Agent
from agentctl_core.testing.agents import FakeTmux, make_context
from agentctl_core.web.realbackend import AgentsBackend


def agent(host: str, key: str, **fields) -> Agent:
    return Agent(key=f"claude-{key}", host=host, kind="claude", **fields)


class Nodes:
    """Stands in for `node.call`: each host answers its records, raises, or waits for a gate."""

    def __init__(self) -> None:
        self.records: dict[str, list] = {}
        self.errors: dict[str, Exception] = {}
        self.gates: dict[str, threading.Event] = {}
        self.answers: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, host, op, payload, timeout=20.0):
        self.calls.append((host, dict(payload)))
        if host in self.gates:
            assert self.gates[host].wait(10)
        if host in self.errors:
            raise self.errors[host]
        if host in self.answers:
            return self.answers[host]
        return {"host": host, "records": to_dict(self.records.get(host, []))}

    def count(self, host: str) -> int:
        return sum(1 for name, _ in self.calls if name == host)


def settle() -> None:
    for done in list(fleet._flights.values()):
        assert done.wait(10)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = FakeClock()
    ctx = make_context(tmp_path, tmux=FakeTmux(), clock=clock)
    restore = records.use(ctx)
    confs = [HostConf("box1", local=True), HostConf("box2", "box2"), HostConf("box3", "box3")]
    nodes = Nodes()
    nodes.records = {"box2": [agent("box2", "k2")], "box3": [agent("box3", "k3")]}
    monkeypatch.setattr(inventory, "hosts", lambda config=None: tuple(confs))
    monkeypatch.setattr(node, "call", nodes)
    fleet.forget()

    def data(name: str, **options):
        return next(d for d in fleet.host_data(**options) if d.conf.name == name)

    def row(name: str, **options):
        return next(h for h in fleet.snapshot(**options).hosts if h.name == name)

    yield SimpleNamespace(ctx=ctx, clock=clock, confs=confs, nodes=nodes, data=data, row=row)
    for gate in nodes.gates.values():
        gate.set()
    settle()
    fleet.forget()
    restore()


def down(host: str, status: str = "unreachable") -> Refused:
    return Refused("host_down", f"{host} cannot be reached", host=host, status=status)


def test_local_only_fleet_matches_agents_backend(env) -> None:
    del env.confs[1:]
    env.ctx.store.create(agent("box1", "main", state="working", task="build"))
    env.ctx.store.create(agent("box1", "sub", parent="claude-main"))
    ours = fleet.snapshot()
    theirs = AgentsBackend(SimpleNamespace()).fleet()
    assert to_dict(ours.cards) == to_dict(theirs.cards)
    assert (ours.hidden_count, ours.hosts[0].counts) == (1, theirs.hosts[0].counts)
    assert len(fleet.snapshot(all=True).cards) == 2
    assert ours.hosts[0].x == {"status": "local"}
    assert env.nodes.calls == []


def test_cached_data_within_max_age_is_not_polled(env) -> None:
    fleet.snapshot()
    env.clock.advance(4)
    assert {c.ref for c in fleet.snapshot().cards} == {"box2/claude-k2", "box3/claude-k3"}
    assert env.nodes.count("box2") == 1
    fleet.snapshot(max_age=60)
    assert env.nodes.count("box2") == 1
    env.clock.advance(2)
    fleet.snapshot()
    assert env.nodes.count("box2") == 2


def test_slow_host_waits_at_most_early_s_then_shows_cache_stale(env) -> None:
    fleet.snapshot()
    env.clock.advance(60)
    env.nodes.gates["box2"] = threading.Event()
    started = time.monotonic()
    snap = fleet.snapshot()
    assert time.monotonic() - started < 3
    cards = {c.ref: c for c in snap.cards}
    assert cards["box2/claude-k2"].host_stale and not cards["box3/claude-k3"].host_stale
    assert [h.stale for h in snap.hosts] == [False, True, False]


def test_finished_slow_poll_updates_cache_for_the_next_snapshot(env) -> None:
    env.nodes.gates["box2"] = threading.Event()
    first = env.row("box2", wait=0.05)
    assert (first.up, first.age_s, first.error) == (False, None, "has not answered yet")
    env.nodes.gates["box2"].set()
    settle()
    assert env.row("box2").up
    assert env.nodes.count("box2") == 1


def test_one_poll_in_flight_per_host(env) -> None:
    env.nodes.gates["box2"] = threading.Event()
    fleet.snapshot(wait=0.05)
    fleet.snapshot(wait=0.05)
    assert env.nodes.count("box2") == 1


def test_touch_polls_again_and_drops_a_poll_it_overtook(env) -> None:
    env.nodes.gates["box2"] = gate = threading.Event()
    env.nodes.records["box2"] = [agent("box2", "old")]
    fleet.host_data(wait=0.05)
    fleet.touch("box2")
    gate.set()
    settle()
    assert env.data("box2", wait=0).polled_at == 0.0  # the overtaken answer was not kept
    settle()
    env.nodes.records["box2"] = [agent("box2", "new")]
    fleet.touch("box2")
    assert [r.key for r in env.data("box2").records] == ["claude-new"]


def test_backoff_10_20_40_60_then_60(env) -> None:
    fleet.snapshot()
    env.nodes.errors["box2"] = down("box2")
    env.clock.advance(6)
    fleet.snapshot()
    for number, wait in enumerate((10, 20, 40, 60, 60), start=1):
        data = env.data("box2")
        assert (data.failures, data.next_try - env.clock.now()) == (number, wait)
        assert [r.key for r in data.records] == ["claude-k2"]  # the old records stay
        polls = env.nodes.count("box2")
        env.clock.advance(wait - 1)
        fleet.snapshot()
        assert env.nodes.count("box2") == polls
        env.clock.advance(1)
        fleet.snapshot()
        assert env.nodes.count("box2") == polls + 1
    del env.nodes.errors["box2"]
    env.clock.advance(60)
    data = env.data("box2")
    assert (data.status, data.failures, data.next_try, data.error) == ("ok", 0, 0.0, None)


def test_down_host_does_not_delay_others(env) -> None:
    env.nodes.gates["box2"] = threading.Event()
    rows = {h.name: h for h in fleet.snapshot(wait=0.5).hosts}
    assert (rows["box2"].up, rows["box3"].up, rows["box3"].age_s) == (False, True, 0.0)
    env.nodes.errors["box3"] = down("box3", "timeout")
    env.clock.advance(6)
    row = env.row("box3", wait=0.5)
    assert (row.up, row.x, row.error) == (False, {"status": "timeout"}, "box3 cannot be reached")


def test_unpolled_host_not_down(env) -> None:
    env.confs[1] = HostConf("box2", "box2", tmux=False)
    row = env.row("box2")
    assert (row.up, row.stale, row.x) == (True, False, {"status": "unpolled"})
    assert env.nodes.count("box2") == 0


def test_off_and_config_hosts_never_polled(env) -> None:
    env.confs[1] = HostConf("box2", "box2", mode="off")
    env.confs[2] = HostConf("box3", "-x", error="bad ssh destination")
    rows = fleet.snapshot().hosts
    assert [(h.up, h.x["status"], h.error) for h in rows[1:]] == [
        (False, "off", None),
        (False, "config", "bad ssh destination"),
    ]
    assert env.nodes.calls == []


def test_hostile_answer_records_of_other_host_dropped_bad_counted_capped(env, monkeypatch) -> None:
    good = to_dict(agent("box2", "good"))
    env.nodes.answers["box2"] = {
        "records": [
            good,
            good,  # twice
            to_dict(agent("box1", "forged")),
            {"key": "nohost"},
            {**good, "key": "../up"},
            {**good, "key": "claude-odd", "state": "exploded"},
            {**good, "key": "claude-wide", "task": "\ud800"},
            "text",
        ],
        "rev": 7,
    }
    data = env.data("box2")
    assert [r.key for r in data.records] == ["claude-good"]
    assert data.bad == 6
    assert env.row("box2").x == {"status": "ok", "bad": 6}
    monkeypatch.setattr(fleet, "RECORDS_MAX", 3)
    env.nodes.answers["box2"] = {"records": [{**good, "key": f"claude-{n}"} for n in range(9)]}
    fleet.touch("box2")
    assert len(env.data("box2").records) == 3


@pytest.mark.parametrize("answer", [{"records": "none"}, {}, {"same": True}])
def test_not_a_list_is_garbled(env, answer) -> None:
    env.nodes.answers["box2"] = answer
    data = env.data("box2")
    assert (data.status, data.failures, data.records) == ("garbled", 1, ())


def test_unchanged_dump_only_renews_the_time(env) -> None:
    env.nodes.answers["box2"] = {"records": [to_dict(agent("box2", "k2"))], "rev": "abc"}
    fleet.snapshot()
    env.nodes.answers["box2"] = {"host": "box2", "rev": "abc", "same": True}
    env.clock.advance(100)
    data = env.data("box2")
    assert [c[1].get("have") for c in env.nodes.calls if c[0] == "box2"] == [None, "abc"]
    assert ([r.key for r in data.records], data.polled_at) == (["claude-k2"], env.clock.now())


def test_stale_after_45_s_marks_cards(env) -> None:
    fleet.snapshot()
    env.clock.advance(46)
    snap = fleet.snapshot(max_age=1000)
    assert all(c.host_stale for c in snap.cards)
    env.clock.advance(-2)
    assert not any(c.host_stale for c in fleet.snapshot(max_age=1000).cards)


def test_rev_moves_only_on_real_change_not_on_time(env) -> None:
    first = fleet.snapshot()
    env.clock.advance(20)
    second = fleet.snapshot()
    assert (second.rev, second.epoch) == (first.rev, first.epoch)
    assert fleet.snapshot(all=True).rev == first.rev
    env.nodes.records["box2"] = [agent("box2", "k2", state="working")]
    env.clock.advance(20)
    assert fleet.snapshot().rev == first.rev + 1


def test_host_colours_by_position_unless_configured(env) -> None:
    env.confs[2] = HostConf("box3", "box3", colour=7)
    assert [h.colour for h in fleet.snapshot().hosts] == [39, 141, 7]


def test_agentless_panes_keep_their_first_seen_time(env, monkeypatch) -> None:
    env.confs[1] = HostConf("box2", "box2", mode="agentless")

    def panes(conf, *, timeout=10.0):
        return [agent("box2", "1", state_since=iso(env.clock.now()))]

    monkeypatch.setattr(agentless, "panes", panes)
    first = fleet.snapshot()
    env.clock.advance(30)
    second = fleet.snapshot()
    assert second.rev == first.rev
    assert env.data("box2").records[0].state_since == iso(env.clock.now() - 30)
    assert env.nodes.count("box2") == 0


HANGING = """
import threading
from agentctl_core.hosts import fleet, inventory, node
from agentctl_core.hosts.inventory import HostConf

confs = (HostConf("box1", local=True), HostConf("box2", "box2"))
inventory.hosts = lambda config=None: confs
node.call = lambda *args, **kwargs: threading.Event().wait()
print(fleet.snapshot(wait=0.2).hosts[1].up)
"""


def test_a_host_that_never_answers_does_not_keep_the_program_alive(tmp_path: Path) -> None:
    env = {**os.environ, "ACTL_HOME": str(tmp_path / "home")}
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-P", "-c", HANGING],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert done.stdout.strip() == "False"
    assert time.monotonic() - started < 3


def test_fleet_through_fake_ssh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agentctl_core.hosts import setup
    from agentctl_core.testing import fakessh

    home = tmp_path / "box2"
    home.mkdir()
    fakessh.install(tmp_path, monkeypatch, {"box2": home})
    archive = setup.build(tmp_path)
    installed = home / inventory.NODE_PATH
    installed.parent.mkdir(parents=True)
    installed.write_bytes(archive.read_bytes())
    far = make_context(home)  # the other machine's records: <home>/actl
    far.store.create(Agent(key="claude-far", host="box2", kind="claude", state="idle"))
    here = make_context(tmp_path)
    here.config = Config({"hosts": [{"name": "box2"}]})
    restore = records.use(here)
    fleet.forget()
    try:
        snap = fleet.snapshot(wait=30)
        assert [(h.name, h.x["status"]) for h in snap.hosts] == [
            ("box1", "local"),
            ("box2", "ok"),
        ], json.dumps(to_dict(snap.hosts))
        assert [c.ref for c in snap.cards] == ["box2/claude-far"]
        person = Actor("cli", human=True)
        renamed = route.set_user_fields("claude-far", {"name": "builder"}, actor=person)
        assert renamed.name == "builder"
        assert route.resolve("builder").key == "claude-far"  # the change was polled at once
        unchanged = fleet.snapshot(max_age=0, wait=30)
        assert fleet.snapshot(max_age=0, wait=30).rev == unchanged.rev  # "same" keeps them
        assert [c.name for c in unchanged.cards] == ["builder"]
        swept = sweep.sweep(actor=person)
        assert (swept.items, swept.skipped) == ((), {})
    finally:
        restore()
        fleet.forget()


def test_the_version_a_machine_answers_with_is_shown(env) -> None:
    env.nodes.answers["box2"] = {"records": [], "rev": "abc", "version": "9.1.0"}
    assert env.row("box2").version == "9.1.0"
    env.nodes.answers["box2"] = {"rev": "abc", "same": True, "version": "9.2.0"}
    env.clock.advance(100)
    assert env.row("box2").version == "9.2.0"
    env.nodes.answers["box2"] = {"rev": "abc", "same": True, "version": ["\x1b[2J"]}
    env.clock.advance(100)
    assert env.row("box2").version is None  # what is not a short text is not shown


def test_a_machine_that_calls_itself_by_another_name_is_reported(env) -> None:
    env.nodes.answers["box2"] = {"host": "other", "records": [to_dict(agent("other", "k2"))]}
    data = env.data("box2")
    assert (data.status, data.records) == ("garbled", ())
    assert "calls itself 'other'" in data.error and "host_name" in data.error
