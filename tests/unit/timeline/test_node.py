"""Node op `journal`: what it accepts and what it answers."""

import sys
import types

import pytest

from agentctl_core.agents import records
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Page, TimelineEvent
from agentctl_core.testing.agents import make_context
from agentctl_core.timeline import node

BASE = {"what": "page", "start": 1000.0, "end": 2000.0}


@pytest.fixture
def asked(tmp_path, monkeypatch):
    restore = records.use(make_context(tmp_path, clock=FakeClock(5000)))
    seen = {"stale": ()}

    def local_page(scope, window, kinds, limit, cursor, *, budget_s):
        seen.update(scope=scope, window=window, kinds=kinds, limit=limit, budget=budget_s)
        event = TimelineEvent("t", "agent.sent", "box1/fake-a", "box1", None, {}, "box1:d:1")
        return Page((event,), cursor="c", more=True, stale=seen["stale"])

    def local_lanes(scope, window, res, *, now, budget_s):
        seen.update(scope=scope, res=res, now=now, budget=budget_s)
        found = {"start": window[0], "end": window[1], "res": 60, "truncated": False}
        return found | {"lanes": [], "stale": list(seen["stale"])}

    query = types.ModuleType("agentctl_core.timeline.query")
    query.Scope = types.SimpleNamespace
    query.local_page, query.local_lanes = local_page, local_lanes
    monkeypatch.setitem(sys.modules, query.__name__, query)
    yield seen
    restore()


def test_a_page(asked):
    sent = BASE | {"refs": ["box1/fake-a"], "kinds": ["agent.sent"], "limit": 5, "from": "box2"}
    answer = node.handle(sent)
    assert answer["events"][0]["id"] == "box1:d:1" and answer["events"][0]["group"] is None
    assert (answer["more"], answer["cursor"], answer["behind"]) == (True, "c", False)
    assert asked["scope"].refs == ("box1/fake-a",) and asked["budget"] == 5.0
    assert (asked["window"], asked["limit"]) == ((1000.0, 2000.0), 5)
    asked["stale"] = ("box1",)
    assert node.handle(BASE)["behind"] is True


def test_lanes(asked):
    answer = node.handle(BASE | {"what": "lanes", "res": 60, "host": "box1"})
    assert answer["res"] == 60 and answer["behind"] is False and answer["stale"] == []
    assert (asked["res"], asked["now"], asked["scope"].host) == (60, 5000, "box1")
    asked["stale"] = ("box1",)
    assert node.handle(BASE | {"what": "lanes"})["behind"] is True


def test_no_refs_means_nothing(asked):
    assert node.handle(BASE | {"refs": []})["events"] == []
    assert "scope" not in asked


@pytest.mark.parametrize(
    "bad",
    [
        {"what": "lines"},
        {"start": "1000"},
        {"end": 900.0},
        {"end": float("inf")},
        {"ref": "fake-a"},
        {"ref": "box1/../x"},
        {"refs": ["box1/fake-a"] * 1001},
        {"refs": "box1/fake-a"},
        {"host": "-x y"},
        {"kinds": [1]},
        {"limit": 0},
        {"limit": 2001},
        {"limit": True},
        {"res": -1},
        {"cursor": 5},
    ],
)
def test_bad_payloads(asked, bad):
    with pytest.raises(Refused) as error:
        node.handle(BASE | bad)
    assert error.value.code == "bad_request"
