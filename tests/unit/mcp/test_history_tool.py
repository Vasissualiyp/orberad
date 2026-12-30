"""The tool `fleet_history`."""

import sys
import types

import pytest

from orberad.agents import records
from orberad.hosts import route
from orberad.kernel.clock import FakeClock, parse
from orberad.kernel.errors import NotFound, Refused
from orberad.mcp import history
from orberad.model.types import Agent, Group, Page, Registry, SearchResult, TimelineEvent
from orberad.testing.agents import make_context
from orberad.timeline import groupmap, remote

NOW = 1_767_268_800.0


@pytest.fixture
def seen(tmp_path, monkeypatch):
    restore = records.use(make_context(tmp_path, clock=FakeClock(NOW)))
    calls = []
    events = [
        TimelineEvent("2026-01-01T11:00:00+00:00", "agent.sent", "box1/fake-a", "box1", "g-a",
                      {"text": "ghp_" + "a" * 36}, "box1:d:2"),
        TimelineEvent("2026-01-01T10:00:00+00:00", "host.up", None, "box2", None, {}, "box1:d:1"),
    ]  # fmt: skip

    def page(scope, window, kinds, limit):
        calls.append((scope, window, kinds, limit))
        return Page(tuple(events), more=True, stale=("box2",))

    derive = types.ModuleType("orberad.timeline.derive")
    derive.summary = lambda ev: f"sent: {ev.data.get('text', '')}"
    monkeypatch.setitem(sys.modules, derive.__name__, derive)
    monkeypatch.setattr(remote, "page", page)

    def resolve(text):
        if text != "alice":
            raise NotFound(f"no agent {text!r}")
        return Agent(key="fake-a", host="box1", kind="fake")

    monkeypatch.setattr(route, "resolve", resolve)
    registry = Registry(rev=1, groups=(Group("g-a", "Web", 1),))
    monkeypatch.setattr(groupmap.groups, "view", lambda: registry)
    yield calls
    restore()


def call(**args):
    return history.handler(args, None)


def test_the_timeline_answer(seen):
    answer = call()
    assert answer["more"] is True and answer["stale"] == ["box2"]
    assert answer["note"] == history.NOTE
    assert [e["ts"][11:13] for e in answer["events"]] == ["11", "10"]
    assert answer["events"][0]["group"] == "g-a" and "ghp_" not in str(answer)
    scope, window, kinds, limit = seen[0]
    assert (scope, kinds, limit) == (None, None, 100)
    assert parse(window[1]) - parse(window[0]) == 86400


@pytest.mark.parametrize(
    ("args", "scope"),
    [
        ({"target": "alice"}, "box1/fake-a"),
        ({"group": "Web"}, "group:g-a"),
        ({"host": "box2"}, "host:box2"),
    ],
)
def test_scopes(seen, args, scope):
    call(**args, since="30d", kinds=["agent.sent"], limit=900)
    assert seen[0][0] == scope and seen[0][2] == ["agent.sent"] and seen[0][3] == 300


def test_refusals(seen):
    with pytest.raises(NotFound):
        call(target="bob")
    for args in ({"since": "31d"}, {"since": "soon"}, {"host": "a", "group": "Web"}):
        with pytest.raises(Refused) as error:
            call(**args)
        assert error.value.code == "bad_request"
    assert seen == []


@pytest.mark.parametrize(("given", "sent"), [(None, 20), (7, 7), (300, 50)])
def test_a_query_searches_as_before(seen, monkeypatch, given, sent):
    asked = []

    def search(query, *, limit):
        asked.append((query, limit))
        return SearchResult(hits=(), partial=False)

    monkeypatch.setattr(history.route, "search", search)
    args = {"query": "bug"} | ({"limit": given} if given else {})
    assert history.handler(args, None) == {"hits": [], "partial": False}
    assert asked == [("bug", sent)] and seen == []
