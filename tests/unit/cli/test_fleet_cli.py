"""`actl ls`, `new`, `send`, `peek` and `kill` over every machine, through `cli.main.run`."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import groups
from agentctl_core.agents import rails, records
from agentctl_core.auth.contrib import Auth
from agentctl_core.cli import ls, main
from agentctl_core.cli.contrib import Commands
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.hosts import fleet, node, route
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.clock import SystemClock
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.codec import to_dict
from agentctl_core.model.records import RecordStore
from agentctl_core.model.types import Actor, Agent, PaneText
from agentctl_core.testing import fakessh
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

PERSON = Actor("cli", human=True)
CONFIG = """\
[agents]
default_kind = "memory"
[[hosts]]
name = "box2"
node = ["python3", "-P", "-m", "agentctl_core"]
[[hosts]]
name = "box3"
node = ["python3", "-P", "-m", "agentctl_core"]
"""
SINCE = "2026-01-01T00:00:00Z"


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def agent(host: str, ident: str, **fields) -> Agent:
    fields.setdefault("state", "idle")
    return Agent(key=f"memory-{ident}", host=host, kind="memory", state_since=SINCE, **fields)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    monkeypatch.chdir(tmp_path)
    (tmp_path / "actl" / "config").mkdir(parents=True)
    (tmp_path / "actl" / "config" / "config.toml").write_text(CONFIG)
    ctx = make_context(tmp_path, tmux=FakeTmux())
    restores = [records.use(ctx), install_harness(InMemoryHarness())]
    fleet.forget()
    booted = boot(
        [CorePoints(), Harnesses(), Auth(), Commands()], paths=ctx.paths, config=ctx.config
    )

    def run(*argv: str, stdin: str | None = None) -> SimpleNamespace:
        out, err = io.StringIO(), io.StringIO()
        monkeypatch.setattr(sys, "stderr", err)
        if stdin is not None:
            monkeypatch.setattr(sys, "stdin", Terminal(stdin))
        status = main.run(list(argv), booted, out, err)
        return SimpleNamespace(status=status, out=out.getvalue(), err=err.getvalue())

    yield SimpleNamespace(ctx=ctx, run=run, tmp=tmp_path)
    fleet.forget()
    for restore in reversed(restores):
        restore()


@pytest.fixture
def nodes(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The other machines without a process: what each holds; a machine not named is down."""
    held: dict[str, list[Agent]] = {"box2": [], "box3": []}
    asked: list[str] = []

    def call(host, op, payload, timeout=20.0):
        asked.append(host)
        if host not in held:
            raise Refused("host_down", f"{host} cannot be reached: no route", status="unreachable")
        return {"records": to_dict(held[host])}

    monkeypatch.setattr(node, "call", call)
    return SimpleNamespace(held=held, asked=asked)


def test_ls_shows_both_machines_and_a_down_one_below(env, monkeypatch) -> None:
    home = env.tmp / "box2"
    home.mkdir()
    fakessh.install(env.tmp, monkeypatch, {"box2": home})  # box3 does not resolve
    paths = Paths.from_env({"ACTL_HOME": str(home / "actl")})
    paths.ensure()
    journal = Journal(paths.journal_dir, clock=SystemClock())
    store = RecordStore(paths, host="box2", journal=journal, clock=SystemClock())
    store.create(agent("box2", "far", task="far work"))
    env.ctx.store.create(agent("box1", "near", task="near work"))

    done = env.run("ls", "-a")

    assert done.status == 0, done.err
    assert "near work" in done.out and "far work" in done.out
    down = done.out.strip().splitlines()[-1]
    assert down.startswith("box3: unreachable - ") and "Could not resolve" in down
    found = json.loads(env.run("ls", "-a", "--json").out)
    assert {c["ref"] for c in found["cards"]} == {"box1/memory-near", "box2/memory-far"}
    assert [(h["name"], h["up"]) for h in found["hosts"]] == [
        ("box1", True),
        ("box2", True),
        ("box3", False),
    ]


def test_ls_filters_host_and_group(env, nodes) -> None:
    env.ctx.store.create(agent("box1", "near"))
    env.ctx.store.create(agent("box1", "over", state="dead"))
    nodes.held["box2"] = [agent("box2", "far"), agent("box2", "child", parent="memory-far")]
    groups.apply("new", PERSON, None, name="Lab Work")
    groups.apply("set", PERSON, None, ids=["box2/memory-far"], group="g-lab-work")

    def keys(*argv: str) -> set[str]:
        done = env.run("ls", "--json", *argv)
        assert done.status == 0, done.err
        return {c["key"].removeprefix("memory-") for c in json.loads(done.out)["cards"]}

    assert keys() == {"near", "far", "child"}
    assert keys("-a") == {"near", "over", "far", "child"}
    assert keys("--main") == {"near", "far"}
    assert keys("--host", "box2") == {"far", "child"}
    assert keys("--group", "lab   work", "--main") == {"far"}
    assert keys("--group", "g-lab-work", "--host", "box1") == set()
    assert keys("--group", "-") == {"near"}
    assert env.run("ls", "--group", "nothing").status == 4
    assert env.run("ls", "--host", "box9").status == 4


def test_ls_marks_stale_cards_and_keeps_names_of_a_machine_that_failed(env, nodes) -> None:
    nodes.held["box2"] = [agent("box2", "far", task="far work")]
    assert env.run("ls").status == 0
    del nodes.held["box2"]
    done = env.run("ls", "--fresh")
    (line,) = [x for x in done.out.splitlines() if "far work" in x]
    assert line.endswith("(stale)")
    assert any(x.startswith("box2: unreachable - ") and "old)" in x for x in done.out.splitlines())


def test_ls_waits_longer_only_for_a_machine_never_asked(env, nodes, monkeypatch) -> None:
    waits: list[float] = []
    real = fleet.host_data

    def host_data(*, max_age=None, wait=fleet.EARLY_S):
        waits.append(wait)
        return real(max_age=max_age, wait=wait)

    monkeypatch.setattr(fleet, "host_data", host_data)
    env.run("ls")
    assert ls.FIRST_WAIT_S in waits
    del nodes.held["box3"]  # now one has answered and one is about to fail
    env.run("ls", "--fresh")
    waits.clear()
    env.run("ls")
    assert ls.FIRST_WAIT_S not in waits and max(waits) == fleet.EARLY_S


def test_ls_fresh_asks_a_machine_that_just_failed(env, nodes) -> None:
    del nodes.held["box3"]
    env.run("ls")
    nodes.asked.clear()
    env.run("ls")
    assert "box3" not in nodes.asked  # backed off
    env.run("ls", "--fresh")
    assert "box3" in nodes.asked


def test_new_on_box2_starts_in_its_home(env, monkeypatch) -> None:
    specs = []

    def start(spec):
        specs.append(spec)
        return groups.StartResult(agent(spec.host or "box1", "new"), None, None, None)

    monkeypatch.setattr(groups, "start", start)
    done = env.run("new", "--host", "box2", "--join-project", "demo", "do it")
    assert done.status == 0, done.err
    env.run("new", "--host", "box2", "-C", "~/app")
    env.run("new", "--host", "box1", "-C", "app")
    env.run("new")
    assert (specs[0].host, specs[0].cwd, specs[0].join_project) == ("box2", "~", "demo")
    assert specs[0].kind == "memory" and specs[0].prompt == "do it"
    assert specs[1].cwd == "~/app"  # that machine's home, not this one's
    assert specs[2].cwd == str(env.tmp / "app") and specs[3].cwd == str(env.tmp)


def test_new_resolves_the_group_name_and_refuses_an_unknown_one_before_starting(
    env, monkeypatch
) -> None:
    groups.apply("new", PERSON, None, name="Lab Work")
    specs = []

    def start(spec):
        specs.append(spec)
        return groups.StartResult(agent("box1", "new"), spec.group, "p-demo", None)

    monkeypatch.setattr(groups, "start", start)
    done = env.run("new", "--group", " lab  work ", "--json")
    card = json.loads(done.out)["card"]
    assert specs[0].group == "g-lab-work"
    assert (card["group_id"], card["project_id"]) == ("g-lab-work", "p-demo")
    refused = env.run("new", "--group", "nothing")
    assert refused.status == 4 and "no group 'nothing'" in refused.err and len(specs) == 1


def test_new_prints_join_error_and_exits_0(env, monkeypatch) -> None:
    failed = {"code": "host_down", "text": "the hub\x1b[2J does not answer"}
    result = groups.StartResult(agent("box1", "new"), None, None, failed)
    monkeypatch.setattr(groups, "start", lambda spec: result)
    done = env.run("new")
    assert done.status == 0 and "see it with: actl peek " in done.out
    assert done.err == "started, but not joined: the hub does not answer\n"
    assert json.loads(env.run("new", "--json").out)["join_error"] == failed


def test_new_passes_the_calling_agent(env, monkeypatch) -> None:
    specs = []

    def start(spec):
        specs.append(spec)
        return groups.StartResult(agent("box1", "new"), None, None, None)

    monkeypatch.setattr(groups, "start", start)
    monkeypatch.setenv("ACTL_AGENT", "memory-caller")
    env.run("new")
    assert specs[0].actor.agent == "box1/memory-caller" and not specs[0].actor.human


def test_send_peek_kill_go_through_route(env, monkeypatch) -> None:
    far = agent("box2", "far", task="far work")
    calls: list[tuple] = []

    def recorder(name, result):
        def call(*args, **kwargs):
            calls.append((name, args, kwargs))
            return result

        monkeypatch.setattr(route, name, call)

    recorder("send", far)
    recorder("peek", PaneText("screen\x1b]0;x\x07 text", 80, 24))
    recorder("resolve", far)
    recorder("kill", far)

    assert env.run("send", "far", "hello", "there").status == 0
    name, args, kwargs = calls.pop()
    assert (name, args) == ("send", ("box2/memory-far", "hello there")) and kwargs["enter"]
    assert calls.pop()[:2] == ("resolve", ("far",))  # resolved first, for the limits
    assert env.run("peek", "far", "-n", "5").out == "screen text\n"
    assert calls.pop()[2]["lines"] == 5
    calls.clear()

    refused = env.run("kill", "far")
    assert refused.status == 2 and "use --yes" in refused.err
    no = env.run("kill", "far", stdin="n\n")
    assert no.status == 1 and "Kill " in no.err and "far work" in no.err
    assert [c[0] for c in calls] == ["resolve", "resolve"]  # nothing was ended
    assert env.run("kill", "far", stdin="yes\n").status == 0
    assert calls[-1][:2] == ("kill", ("box2/memory-far",))
    assert env.run("kill", "far", "--yes").status == 0


def test_ls_after_a_write_waits_long_only_for_a_machine_that_never_answered(
    env, nodes, monkeypatch
) -> None:
    waits: list[float] = []
    real = fleet.host_data

    def host_data(*, max_age=None, wait=fleet.EARLY_S):
        waits.append(wait)
        return real(max_age=max_age, wait=wait)

    monkeypatch.setattr(fleet, "host_data", host_data)
    assert env.run("ls").status == 0  # both have answered now
    fleet.touch("box2")  # what a write there does
    waits.clear()
    env.run("ls")
    assert ls.FIRST_WAIT_S not in waits


def test_ls_waits_once_for_a_slow_machine(env, nodes, monkeypatch) -> None:
    waits: list[float] = []
    real = fleet.host_data

    def host_data(*, max_age=None, wait=fleet.EARLY_S):
        waits.append(wait)
        return real(max_age=max_age, wait=wait)

    monkeypatch.setattr(fleet, "host_data", host_data)
    env.run("ls")
    assert [wait for wait in waits if wait] == [ls.FIRST_WAIT_S]  # not again for the groups


def test_new_inside_an_agent_takes_no_ref_or_origin_of_a_plugin(env, monkeypatch) -> None:
    monkeypatch.setenv("ACTL_AGENT", "memory-lead")
    for label in (("--ref", "planner=task/t1"), ("--origin", "planner")):
        done = env.run("new", "-k", "fake", *label, "--json")
        assert done.status == 3 and json.loads(done.err)["code"] == "inside_agent", done


def test_new_takes_an_origin_and_refs(env, monkeypatch) -> None:
    specs = []

    def start(spec):
        specs.append(spec)
        return groups.StartResult(agent("box1", "new"), None, None, None)

    monkeypatch.setattr(groups, "start", start)
    argv = ("new", "--origin", "jobs", "--ref", "jobs=app/42", "--ref", "planner=task/t1")
    assert env.run(*argv).status == 0
    assert specs[0].origin == "jobs"
    assert specs[0].refs == {"jobs": "app/42", "planner": "task/t1"}
    env.run("new")
    assert (specs[1].origin, specs[1].refs) == ("user", {})
    assert specs[0].actor.agent is None
    for bad in (("--origin", "Jobs!"), ("--ref", "jobs"), ("--ref", "jobs=a b"), ("--ref", "=x")):
        assert env.run("new", *bad).status == 2
    assert len(specs) == 2
