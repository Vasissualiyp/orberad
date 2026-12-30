"""The tools that reach the outbox, the whole fleet and the groups."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.groups import lineage
from agentctl_core.hosts import route, sweep
from agentctl_core.mcp import results, server, tools
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Actor, Agent, SearchHit, SearchResult
from agentctl_core.testing.agents import make_context

ME = "box1/fake-me"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    context = make_context(tmp_path)
    restore = records.use(context)
    work = tmp_path / "work"
    work.mkdir()
    record = context.store.create(Agent(key="fake-me", host="box1", kind="fake", cwd=str(work)))
    me = Caller(Actor("mcp", agent=ME), ME, record)
    nobody = Caller(Actor("mcp", agent="unknown"), None, None)

    def call(name: str, args: dict, who: Caller = me):
        one = server.Server(tools.CORE, lambda: who)
        params = {"name": name, "arguments": args}
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        result = one.handle(message)["result"]
        return result["isError"], json.loads(result["content"][0]["text"])

    yield SimpleNamespace(work=work, call=call, nobody=nobody)
    restore()


def test_publishes_into_the_callers_outbox(world) -> None:
    (world.work / "report.txt").write_text("done")
    failed, body = world.call("fleet_publish_file", {"path": "report.txt"})
    assert not failed
    assert body == {"name": "report.txt", "bytes": 4, "rel": ".actl/outbox/report.txt"}
    assert (world.work / body["rel"]).read_text() == "done"


def test_relative_path_joined_to_caller_cwd(world, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []

    def publish(path, *, actor, move=False):
        asked.append((path, actor.agent))
        return {"name": "a", "bytes": 1, "rel": "r"}

    monkeypatch.setattr(agents, "outbox_publish", publish)
    world.call("fleet_publish_file", {"path": "sub/a.txt"})
    world.call("fleet_publish_file", {"path": "/elsewhere/a.txt"})
    assert asked == [(str(world.work / "sub" / "a.txt"), ME), ("/elsewhere/a.txt", ME)]


def test_file_outside_is_refused(world, tmp_path: Path) -> None:
    failed, body = world.call("fleet_publish_file", {"path": "/etc/hostname"})
    assert failed and body["code"] == "bad_request"


def test_unknown_caller_refused(world, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agents, "outbox_publish", lambda *a, **k: pytest.fail("published"))
    failed, body = world.call("fleet_publish_file", {"path": "a"}, world.nobody)
    assert failed and body["code"] == "human_only"


def test_history_searches_every_machine(world, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []

    def search(query, *, limit):
        asked.append((query, limit))
        return SearchResult((SearchHit("box2/fake-a", "t1", "text"),) if query == "hit" else ())

    monkeypatch.setattr(route, "search", search)
    assert world.call("fleet_history", {"query": "none"})[1] == {"hits": [], "partial": False}
    body = world.call("fleet_history", {"query": "hit", "limit": 3})[1]
    assert body["hits"][0]["ref"] == "box2/fake-a" and body["note"] == results.DATA_NOTE
    assert asked == [("none", 20), ("hit", 3)]


@pytest.mark.parametrize("name", ["duplicate", "handoff"])
def test_new_agents_join_through_lineage(world, monkeypatch: pytest.MonkeyPatch, name) -> None:
    asked = []

    def run(ref, spec, *, actor):
        asked.append((ref, actor.agent))
        return Agent(key="fake-new", host="box1", kind="fake")

    monkeypatch.setattr(route, "resolve", lambda text: records.context().store.get("fake-me"))
    monkeypatch.setattr(lineage, name, run)
    assert world.call(f"fleet_{name}", {"ref": "me"})[1]["ref"] == "box1/fake-new"
    assert asked == [(ME, ME)]


def test_cleanup_forgets_what_it_deleted(world, monkeypatch: pytest.MonkeyPatch) -> None:
    forgotten = []
    items = (
        sweep.SweepItem("box2/fake-a", deleted=True),
        sweep.SweepItem("box2/fake-b", code="kept"),
    )
    monkeypatch.setattr(sweep, "sweep", lambda **kw: sweep.SweepResult(kw["dry_run"], items))
    monkeypatch.setattr(lineage, "forget", forgotten.append)
    world.call("fleet_cleanup", {"dry_run": False, "confirm": True})
    assert forgotten == [["box2/fake-a"]]
    monkeypatch.setattr(sweep, "sweep", lambda **kw: sweep.SweepResult(kw["dry_run"]))
    world.call("fleet_cleanup", {})
    assert len(forgotten) == 1
