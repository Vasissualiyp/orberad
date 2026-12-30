"""The history routes, over the made-up fleet and over the real backend."""

import sys
import types
from urllib.parse import quote

import pytest

from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Page, TimelineEvent, Turn, TurnPage
from agentctl_core.testing import web
from agentctl_core.timeline import remote
from agentctl_core.web.fixture import Fixture
from agentctl_core.web.routes.contrib import ApiRoutes


def served(backend):
    return web.InProcessServer([ApiRoutes()], backend)


class Backend(web.StubBackend):
    """Conversations of 250 turns, one a second, the oldest page first cut off."""

    def __init__(self):
        self.asked = []
        self.turns = [Turn(f"t{i}", ts=iso(1000 + i)) for i in range(250)]
        self.turns[200] = Turn("t200")  # a turn without a time
        self.cut = 0  # the turns before this one are lost: the page says there are older ones

    def transcript(self, ref, *, before=None, limit=40, **more):
        if ref != "box1/fake-a":
            raise NotFound("no such agent")
        self.asked.append(before)
        high = len(self.turns) if before is None else int(before)
        low = max(self.cut, high - limit)
        return TurnPage(tuple(self.turns[low:high]), "c", first=str(low), truncated_before=low > 0)

    def timeline(self, scope, start, end, kinds, limit, *, cursor=""):
        self.asked.append((scope, start, end, kinds, limit, cursor))
        return Page((), stale=("box2",))

    def timeline_lanes(self, scope, start, end, res):
        self.asked.append((scope, start, end, res))
        return {"lanes": [], "res": res or 60}


@pytest.fixture
def world():
    backend = Backend()
    with served(backend) as server:
        yield backend, server.session()


def test_the_page_route_passes_the_cursor(world):
    backend, http = world
    answer = http.get("/api/history?scope=box1/fake-a&limit=9999&cursor=1.0%7Cx&kinds=a,b")
    assert answer.json()["stale"] == ["box2"]
    assert backend.asked == [("box1/fake-a", "", "", ["a", "b"], 2000, "1.0|x")]


def test_lanes_and_their_steps(world):
    backend, http = world
    assert http.get("/api/history/lanes?res=300&start=1&end=2").json()["res"] == 300
    assert http.get("/api/history/lanes").status == 200
    assert backend.asked == [(None, "1", "2", 300), (None, "", "", None)]
    for bad in ("7", "x", "-60", "0060"):
        assert http.get(f"/api/history/lanes?res={bad}").status == 400


def turn(http, ts, ref="box1/fake-a"):
    return http.get(f"/api/history/turn?ref={ref}&ts={quote(ts)}")


def test_the_turn_at_a_time(world):
    backend, http = world
    assert turn(http, iso(1240)).json() == {"turn": "t240", "exact": True}
    assert turn(http, iso(1200.5)).json() == {"turn": "t199", "exact": True}
    backend.asked.clear()
    assert turn(http, iso(1010)).json() == {"turn": "t10", "exact": True}
    assert backend.asked == [None, "150", "50"]
    assert turn(http, iso(1900)).json() == {"turn": "t249", "exact": False}
    # before the first turn of a conversation held from its beginning: its first turn
    assert turn(http, iso(998.5)).json() == {"turn": "t0", "exact": True}  # "Started" just before
    assert turn(http, iso(995)).json() == {"turn": "t0", "exact": False}
    assert turn(http, iso(10)).json() == {"turn": "t0", "exact": False}


def test_a_time_before_what_the_conversation_keeps_has_no_turn(world):
    backend, http = world
    backend.cut = 100  # the turns before t100 are gone
    assert turn(http, iso(1050)).json() == {"turn": None, "exact": False}
    assert turn(http, iso(1150)).json() == {"turn": "t150", "exact": True}


def test_the_turn_is_looked_for_ten_pages_back(world):
    backend, http = world
    backend.turns = [Turn(f"t{i}", ts=iso(1000 + i)) for i in range(1500)]
    assert turn(http, iso(1100)).json()["turn"] is None
    assert len(backend.asked) == 10


def test_bad_turn_requests(world):
    _, http = world
    assert turn(http, iso(1240), "box1/fake-none").status == 404
    assert turn(http, "later").status == 400
    assert http.get("/api/history/turn?ts=2026-01-01").status == 400


def test_over_the_made_up_fleet():
    fixture = Fixture()
    with served(fixture.backend) as server:
        http = server.session()
        whole = http.get("/api/history?limit=2").json()
        assert whole["more"] and len(whole["events"]) == 2
        rest = http.get(f"/api/history?limit=2&cursor={quote(whole['cursor'])}").json()
        assert parse(rest["events"][0]["ts"]) <= parse(whole["events"][-1]["ts"])  # newest first
        assert rest["events"][0]["id"] not in {e["id"] for e in whole["events"]}
        assert http.get("/api/history?cursor=nonsense").status == 400
        ref, page = next(
            (card.ref, found)
            for card in fixture.backend.fleet().cards
            if (found := fixture.backend.transcript(card.ref)).turns
        )
        last = page.turns[-1]
        assert turn(http, last.ts, ref).json() == {"turn": last.id, "exact": True}
        assert turn(http, last.ts, "box1/fake-none").status == 404


def test_over_the_real_backend(monkeypatch):
    from agentctl_core.web.realbackend import AgentsBackend

    def page(scope, window, kinds, limit, cursor):
        if cursor == "bad":
            raise Refused("bad_request", "bad cursor")
        assert (scope, window, kinds, limit) == ("host:box1", ("", ""), None, 200)
        event = TimelineEvent(iso(1), "agent.sent", "box1/fake-a", "box1", id=cursor)
        return Page((event,))

    monkeypatch.setattr(remote, "page", page)
    query = types.ModuleType("agentctl_core.timeline.query")
    monkeypatch.setitem(sys.modules, query.__name__, query)
    backend = AgentsBackend.__new__(AgentsBackend)
    backend.subscribe = lambda fn: lambda: None
    backend.epoch = "a1b2c3"
    with served(backend) as server:
        http = server.session()
        answer = http.get("/api/history?scope=host:box1&cursor=c7")
        assert answer.json()["events"][0]["id"] == "c7"
        assert http.get("/api/history?scope=host:box1&cursor=bad").status == 400
