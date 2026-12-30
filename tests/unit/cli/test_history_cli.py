"""`actl history`."""

import importlib
import io
import json
import sys
import types
from datetime import datetime

import pytest

from agentctl_core.agents import records
from agentctl_core.cli import history, main
from agentctl_core.hosts import route
from agentctl_core.kernel.clock import FakeClock, parse
from agentctl_core.kernel.contrib import CliCommand
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Agent, Group, Page, Registry, TimelineEvent
from agentctl_core.testing.agents import make_context
from agentctl_core.timeline import groupmap, remote

NOW = 1_767_268_800.0
TS = "2026-01-01T11:00:00+00:00"


def event(kind, text="", ref="box1/fake-a", n=1):
    return TimelineEvent(TS, kind, ref, "box1", None, {"text": text}, f"box1:d:{n}")


@pytest.fixture
def world(tmp_path, monkeypatch):
    restore = records.use(make_context(tmp_path, clock=FakeClock(NOW)))
    seen = types.SimpleNamespace(calls=[], stale=(), events=(), progress=False)

    def page(scope, window, kinds, limit=200, **more):
        seen.calls.append((scope, window, kinds, limit, more))
        if seen.progress:
            more["progress"](5, 10)
        return Page(seen.events, stale=seen.stale)

    derive = types.ModuleType("agentctl_core.timeline.derive")
    derive.summary = lambda ev: ev.data["text"]
    monkeypatch.setitem(sys.modules, derive.__name__, derive)
    monkeypatch.setattr(remote, "page", page)

    def resolve(text):
        if text != "alice":
            raise NotFound(f"no agent {text!r}")
        return Agent(key="fake-a", host="box1", kind="fake")

    monkeypatch.setattr(route, "resolve", resolve)
    registry = Registry(rev=1, groups=(Group("g-a", "Web", 1),))
    monkeypatch.setattr(groupmap.groups, "view", lambda: registry)
    yield seen
    restore()


def actl(*argv):
    commands = [CliCommand("history", "history", "agentctl_core.cli.history:Command", "allow")]
    booted = types.SimpleNamespace(
        points=types.SimpleNamespace(
            items=lambda name: commands if name == "core.cli" else [],
        )
    )
    out, err = io.StringIO(), io.StringIO()
    status = main.run(["history", *argv], booted, out, err)
    return status, out.getvalue(), err.getvalue()


def test_text_is_oldest_first_and_names_stale_hosts(world):
    world.events = (event("agent.sent", "second\x1b[31m", n=2), event("agent.sent", "first"))
    world.stale = ("box2",)
    status, out, _ = actl()
    when = datetime.fromtimestamp(parse(TS)).strftime("%Y-%m-%d %H:%M:%S")
    assert status == 0
    assert out.splitlines() == [
        f"{when}  box1/fake-a  agent.sent  first",
        f"{when}  box1/fake-a  agent.sent  second",
        "stale: box2",
    ]
    scope, window, kinds, limit, more = world.calls[0]
    assert (scope, kinds, limit, more["here"], more["budget_s"]) == (None, None, 100, False, 30.0)
    assert (parse(window[0]), parse(window[1])) == (NOW - 86400, NOW)


def test_json_and_options(world):
    world.events = (event("agent.sent", "x"),)
    status, out, _ = actl(
        "alice", "--since", "7d", "--until", TS, "--kinds", "agent.sent,agent.state",
        "--limit", "5", "--here", "--json",
    )  # fmt: skip
    data = json.loads(out)
    assert status == 0 and data["events"][0]["id"] == "box1:d:1"
    assert data["stale"] == [] and data["more"] is False and data["cursor"] == ""
    scope, window, kinds, limit, more = world.calls[0]
    assert scope == "box1/fake-a" and kinds == ["agent.sent", "agent.state"] and limit == 5
    assert more["here"] and parse(window[1]) - parse(window[0]) == 7 * 86400


@pytest.mark.parametrize(
    ("argv", "scope"),
    [(("--group", "web"), "group:g-a"), (("--host", "box2"), "host:box2")],
)
def test_scopes(world, argv, scope):
    assert actl(*argv)[0] == 0
    assert world.calls[0][0] == scope


@pytest.mark.parametrize(
    "argv",
    [
        ("bob",),
        ("--group", "none"),
        ("alice", "--host", "box2"),
        ("--since", "1y"),
        ("--since", "401d"),
        ("--until", "tomorrow"),
        ("--limit", "0"),
    ],
)
def test_bad_requests_exit_2(world, argv):
    status, _, err = actl(*argv)
    assert status == 2 and err.startswith("actl: ")
    assert world.calls == []


def test_progress_goes_to_stderr(world, capsys):
    world.progress = True
    actl()
    assert capsys.readouterr().err == "\rindexing the journal: 5/10 lines\n"


class FakeIndex:
    def __init__(self):
        self.busy, self.closed, self.asked = False, False, []

    def rebuild(self, journal_dir, ctx, *, wait):
        if self.busy:
            raise Refused("busy", "locked")
        self.asked.append((journal_dir.name, ctx, wait))
        return 7

    def close(self):
        self.closed = True


@pytest.fixture
def index(world, monkeypatch):
    held = FakeIndex()
    query = types.ModuleType("agentctl_core.timeline.query")
    query.open_index, query.derive_ctx = lambda: held, lambda: "ctx"
    monkeypatch.setitem(sys.modules, query.__name__, query)
    return held


def test_rebuild_alone_and_with_a_query(world, index):
    status, out, _ = actl("--rebuild-index")
    assert status == 0 and out == "index rebuilt: 7 events from 0 days\n"
    assert index.asked == [("journal", "ctx", 30.0)] and index.closed and world.calls == []
    world.events = (event("agent.sent", "x"),)
    status, out, _ = actl("--rebuild-index", "--since", "7d", "--json")
    assert status == 0 and json.loads(out)["events"][0]["id"] == "box1:d:1"


def test_rebuild_while_the_index_is_written(world, index, capsys):
    index.busy = True
    status, out, _ = actl("--rebuild-index")
    assert status == 1 and out == ""
    assert "the index is being written; try again" in capsys.readouterr().err


def test_a_real_rebuild_gives_the_same_answer(tmp_path, monkeypatch):
    """Over the real index, once it is there."""
    try:
        importlib.import_module("agentctl_core.timeline.index")
    except ModuleNotFoundError:
        pytest.skip("the index is not built yet")
    from agentctl_core.kernel.journal import Journal
    from agentctl_core.kernel.types import Event

    context = make_context(tmp_path, clock=FakeClock(NOW))
    restore = records.use(context)
    try:
        journal = Journal(context.paths.journal_dir)
        for _ in range(3):
            data = {"from": "idle", "to": "working"}
            journal.append(Event("agent.changed", data, "box1/fake-a", TS, "core"))
        before = actl("--since", "7d", "--json", "--here")
        context.paths.state_dir.joinpath("index.db").rename(tmp_path / "index.db.old")
        after = actl("--rebuild-index", "--since", "7d", "--json", "--here")
        assert before[0] == after[0] == 0
        assert len(json.loads(before[1])["events"]) == 3 and before[1] == after[1]
    finally:
        restore()


def test_the_command_is_named_history():
    assert history.Command.run
