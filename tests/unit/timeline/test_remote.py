"""History of several machines: the merge, the cache of a machine that is away, and groups."""

import sys
import threading
import time
import types
from dataclasses import dataclass, replace

import pytest

from orberad.agents import records
from orberad.kernel.clock import FakeClock, iso, parse
from orberad.kernel.errors import Refused
from orberad.model.codec import to_dict
from orberad.model.types import Card, Fleet, Group, Page, Registry, TimelineEvent
from orberad.testing.agents import make_context
from orberad.timeline import groupmap, remote

NOW = 1_767_268_800.0
HOSTS = '[[hosts]]\nname = "box2"\n[[hosts]]\nname = "box3"\n'


@dataclass(frozen=True)
class Scope:
    ref: str | None = None
    refs: tuple[str, ...] | None = None
    host: str | None = None


def parse_scope(text, *, members=None):
    if not text:
        return Scope()
    if text.startswith("group:"):
        found = tuple(members(text[6:]))
        if len(found) > 1000:
            raise Refused("bad_request", "too many")
        return Scope(refs=found)
    return Scope(host=text[5:]) if text.startswith("host:") else Scope(ref=text)


def parse_window(start, end, *, now):
    def read(value, default):
        return default if not value else parse(value)

    high = read(end, now)
    return read(start, high - 86400), min(high, now + 60)


def event(host, n, ago, ref=None, kind="agent.sent"):
    ref = ref or f"{host}/fake-a"
    return TimelineEvent(iso(NOW - ago), kind, ref, host, None, {}, f"{host}:2026-01-01:{n}")


def _key(e):
    return parse(e.ts), e.id


def select(events, start, end, limit, cursor, refs=None):
    before = None
    if cursor:
        t, _, ident = cursor.partition("|")
        before = float(t), ident
    found = [
        e
        for e in sorted(events, key=_key, reverse=True)
        if start <= parse(e.ts) < end
        and (before is None or _key(e) < before)
        and (refs is None or e.ref in refs)
    ]
    return found[:limit], len(found) > limit


class World:
    def __init__(self):
        self.events = {"box1": [], "box2": [], "box3": []}
        self.lanes = {"box1": [], "box2": [], "box3": []}
        self.failing: dict[str, Exception] = {}
        self.behind: set[str] = set()
        self.slow: dict[str, threading.Event] = {}
        self.calls: list[tuple[str, dict]] = []
        self.groups: dict[str, str | None] = {}
        self.titles: dict[str, dict[str, str]] = {"box1": {}, "box2": {}, "box3": {}}

    def local_page(self, scope, window, kinds, limit=200, cursor="", **more):
        refs = scope.refs if scope.refs is not None else scope.ref and (scope.ref,)
        found, over = select(self.events["box1"], *window, limit, cursor, refs)
        stale = ("box1",) if "box1" in self.behind else ()
        return Page(tuple(found), more=over, stale=stale, titles=self.titles["box1"])

    def local_lanes(self, scope, window, res=None, **more):
        start, end = window
        res = res or 60
        found = {"start": start, "end": end, "res": res, "mark_res": res, "truncated": False}
        return found | {"stale": [], "lanes": [dict(x) for x in self.lanes["box1"]]}

    def call(self, host, op, payload, timeout):
        assert op == "journal"
        self.calls.append((host, dict(payload)))
        if host in self.slow:
            self.slow[host].wait(5)
        if host in self.failing:
            raise self.failing[host]
        if payload["what"] == "lanes":
            answer = self.local_lanes(None, (payload["start"], payload["end"]), 300)
            answer["lanes"] = self.lanes[host]
        else:
            found, over = select(
                self.events[host],
                payload["start"],
                payload["end"],
                payload["limit"],
                payload.get("cursor", ""),
                payload.get("refs"),
            )
            answer = {
                "events": to_dict(found),
                "more": over,
                "cursor": "",
                "titles": self.titles[host],
            }
        return answer | {"behind": host in self.behind}

    def snapshot(self, *, all=False, max_age=None):
        cards = [
            Card(
                ref,
                ref.split("/")[0],
                ref.split("/")[1],
                "s",
                "fake",
                "idle",
                "idle",
                "t0",
                group_id=gid,
            )
            for ref, gid in self.groups.items()
        ]
        return Fleet(tuple(cards), rev=1, epoch="e")


@pytest.fixture
def world(tmp_path, monkeypatch):
    config = tmp_path / "orberad" / "config"
    config.mkdir(parents=True)
    (config / "config.toml").write_text(HOSTS)
    restore = records.use(make_context(tmp_path, clock=FakeClock(NOW)))
    w = World()
    query = types.ModuleType("orberad.timeline.query")
    query.Scope, query.parse_scope, query.parse_window = Scope, parse_scope, parse_window
    query.encode_cursor = lambda t, ident: f"{t:.6f}|{ident}"
    query.decode_cursor = lambda text: (float(text.split("|")[0]), text.split("|")[1])
    query.local_page, query.local_lanes = w.local_page, w.local_lanes
    query.glyphs = lambda: {"x.here.ping": "P"}
    monkeypatch.setitem(sys.modules, query.__name__, query)
    registry = Registry(rev=1, groups=(Group("g-b", "Beta", 2), Group("g-a", "Alpha", 1)))
    monkeypatch.setattr(remote.node, "call", w.call)
    monkeypatch.setattr(groupmap.fleet, "snapshot", w.snapshot)
    monkeypatch.setattr(groupmap.groups, "annotate", lambda fleet: fleet)
    monkeypatch.setattr(groupmap.groups, "view", lambda: registry)
    remote.forget()
    groupmap.forget()
    yield w
    restore()
    remote.forget()
    groupmap.forget()


def page(scope=None, limit=200, cursor="", **more):
    return remote.page(scope, (None, None), None, limit, cursor, **more)


def ids(found):
    return [e.id.split(":")[0] + e.id.rsplit(":")[-1] for e in found.events]


def test_all_machines_newest_first(world):
    world.events = {
        "box1": [event("box1", 1, 30)],
        "box2": [event("box2", 1, 10)],
        "box3": [event("box3", 1, 20)],
    }
    found = page()
    assert ids(found) == ["box21", "box31", "box11"]
    assert (found.stale, found.more, found.cursor) == ((), False, "")
    assert parse(found.end) == NOW and parse(found.start) == NOW - 86400


def test_one_cursor_pages_every_machine_without_duplicates(world):
    world.events = {
        host: [event(host, i, 10 * i + n + 1) for i in range(5)]
        for n, host in enumerate(("box1", "box2", "box3"))
    }
    seen, cursor = [], ""
    for _ in range(10):
        found = page(limit=4, cursor=cursor)
        seen += ids(found)
        cursor = found.cursor
        if not found.more:
            break
    assert len(seen) == 15 == len(set(seen))
    assert seen[:3] == ["box10", "box20", "box30"]


def test_events_of_one_moment_keep_the_order_they_were_written_in(world):
    world.events["box2"] = [event("box2", 9, 10), event("box2", 10, 10)]
    newest_first = ["box2:2026-01-01:10", "box2:2026-01-01:9"]
    assert [e.id for e in remote.page("host:box2", (None, None), None).events] == newest_first


def test_a_host_down_serves_its_cache_cut_to_the_window(world):
    world.events["box2"] = [event("box2", 1, 10), event("box2", 2, 5000)]
    assert len(page().events) == 2
    world.failing["box2"] = Refused("host_down", "gone", host="box2")
    found = page()
    assert ids(found) == ["box21", "box22"] and found.stale == ("box2",)
    short = remote.page(None, (iso(NOW - 60), None), None)
    assert ids(short) == ["box21"] and short.stale == ("box2",)


def test_a_cache_runs_out(world, monkeypatch):
    world.events["box2"] = [event("box2", 1, 10)]
    page()
    world.failing["box2"] = Refused("host_down", "gone")
    later = time.monotonic() + remote.CACHE_S + 1
    monkeypatch.setattr(remote, "_now", lambda: later)
    assert page().events == ()


def test_an_old_node_and_one_behind_are_stale(world):
    world.events["box3"] = [event("box3", 1, 10)]
    world.failing["box2"] = Refused("unsupported", "no node op 'journal'")
    world.behind = {"box3", "box1"}
    found = page()
    assert found.stale == ("box1", "box2", "box3")
    assert ids(found) == ["box31"]


def test_a_slow_host_does_not_hold_the_answer(world, monkeypatch):
    monkeypatch.setattr(remote, "WAIT_S", 0.3)
    world.slow["box2"] = gate = threading.Event()
    world.events["box3"] = [event("box3", 1, 10)]
    began = time.monotonic()
    found = page()
    gate.set()
    assert time.monotonic() - began < 3
    assert found.stale == ("box2",) and ids(found) == ["box31"]


def test_questions_nobody_waits_for_any_more_are_not_asked(world, monkeypatch):
    monkeypatch.setattr(remote, "WAIT_S", 0.3)
    # the only slot is taken here, not by a slow machine's thread: under load that one can start
    # after its own wait has ended, gives the slot back at once, and box3 is asked after all
    slot = threading.Semaphore(0)
    monkeypatch.setattr(remote, "_slots", slot)
    before = set(threading.enumerate())  # not a count: a thread of an earlier test may end now
    found = page(scope="host:box3")
    until = time.monotonic() + 10
    while (late := set(threading.enumerate()) - before) and time.monotonic() < until:
        time.sleep(0.01)
    assert not late  # it gave up waiting for the slot
    slot.release()  # the slot is free; a late question would be asked now
    time.sleep(0.3)
    assert found.stale == ("box3",) and world.calls == []


def test_machines_are_asked_at_once(world):
    meeting = threading.Barrier(2, timeout=3)
    inner = world.call

    def together(host, *args, **kwargs):
        meeting.wait()
        return inner(host, *args, **kwargs)

    remote.node.call = together  # the fixture's patch is undone after the test
    assert page().stale == ()


def test_a_scope_of_one_machine_asks_only_it(world):
    world.events["box2"] = [event("box2", 1, 10)]
    assert ids(page("box2/fake-a")) == ["box21"]
    assert ids(page("host:box2")) == ["box21"]
    assert {host for host, _ in world.calls} == {"box2"}
    world.calls.clear()
    page("box1/fake-a")
    page(here=True)
    assert world.calls == []


def test_a_group_travels_as_refs_and_fills_from_here(world):
    world.groups = {"box2/fake-a": "g-a", "box1/fake-a": "g-b"}
    world.events["box2"] = [event("box2", 1, 10)]
    world.events["box1"] = [event("box1", 1, 20), event("box1", 2, 30, "box1/fake-old")]
    found = page("group:g-a")
    assert [(e.id[:4], e.group) for e in found.events] == [("box2", "g-a")]
    sent = world.calls[0][1]
    assert sent["refs"] == ["box2/fake-a"] and "g-a" not in str(sent)
    groups = [e.group for e in page().events]
    assert groups == ["g-a", "g-b", None]
    world.groups["box2/fake-a"] = "g-b"
    groupmap.forget()
    assert page().events[0].group == "g-b"


def test_the_callers_group_map_is_used(world):
    world.events["box1"] = [event("box1", 1, 20)]
    found = page("group:g-x", gmap={"box1/fake-a": "g-x"})
    assert [e.group for e in found.events] == ["g-x"]


def test_an_empty_or_huge_group(world):
    world.events["box1"] = [event("box1", 1, 20)]
    assert page("group:g-none").events == () and world.calls == []
    world.groups = {f"box1/fake-{i}": "g-a" for i in range(1001)}
    groupmap.forget()
    with pytest.raises(Refused) as error:
        page("group:g-a")
    assert error.value.code == "bad_request"


def test_ungrouped_means_living_agents_without_a_group(world, monkeypatch):
    snapshot = world.snapshot
    world.groups = {"box1/fake-a": None, "box1/fake-b": "g-a", "box1/fake-c": None}
    fleet = snapshot()
    cards = tuple(replace(c, state="dead") if c.key == "fake-c" else c for c in fleet.cards)
    monkeypatch.setattr(groupmap.fleet, "snapshot", lambda **_: replace(fleet, cards=cards))
    assert groupmap.members("__none") == ["box1/fake-a"]


def lane(ref, segs=(), marks=()):
    host = ref.split("/")[0]
    found = {"ref": ref, "host": host, "group": None, "gone": False}
    return found | {"segs": [list(s) for s in segs], "marks": [list(m) for m in marks]}


def lanes(**more):
    return remote.lanes(None, (None, None), **more)


def test_lanes_merge_and_sort_by_group(world):
    world.groups = {"box1/fake-a": "g-b", "box2/fake-a": "g-a", "box3/fake-a": None}
    world.lanes = {
        "box1": [lane("box1/fake-a", [(0, 60, "working")])],
        "box2": [lane("box2/fake-a", [(60, 60, "done")]), lane("box2/fake-old", [(0, 1, "idle")])],
        "box3": [
            lane("box3/fake-a", [(0, 5, "idle")]),
            lane("box1/fake-a", marks=[(0, "agent.sent", 1, "box3:d:1")]),
        ],
    }
    found = lanes()
    assert found["res"] == 300 and found["stale"] == [] and found["start"] == NOW - 86400
    rows = [(x["ref"], x["group"], x["gone"]) for x in found["lanes"]]
    assert rows == [
        ("box2/fake-a", "g-a", False),
        ("box1/fake-a", "g-b", False),
        ("box3/fake-a", None, False),
        ("box2/fake-old", None, True),
    ]
    assert found["lanes"][1]["marks"] == [[0, "agent.sent", 1, "box3:d:1"]]
    world.groups["box2/fake-a"] = "g-b"
    groupmap.forget()
    assert {x["group"] for x in lanes()["lanes"][:2]} == {"g-b"}


def test_cached_lanes_move_with_the_window(world):
    world.lanes["box2"] = [
        lane("box2/fake-a", [(0, 100, "working"), (100, 200, "done")], [(10, "agent.sent", 1, "i")])
    ]
    lanes()
    world.failing["box2"] = Refused("host_down", "gone")
    records.context().clock.advance(50)
    found = lanes()
    assert found["stale"] == ["box2"]
    assert found["lanes"][0]["segs"] == [[0, 50, "working"], [50, 200, "done"]]
    assert found["lanes"][0]["marks"] == []


def test_a_malformed_answer_makes_the_host_stale(world):
    world.lanes["box2"] = [{"ref": "box2/fake-a"}]
    assert lanes()["stale"] == ["box2"]


def test_the_machine_of_an_agent_names_it_and_glyphs_and_mark_steps_are_merged(world):
    world.groups = {}
    mine = lane("box1/fake-a", [(0, 60, "working")]) | {"title": ""}
    theirs = lane("box2/fake-b", [(0, 60, "done")]) | {"title": "Read the logs"}
    hint = lane("box1/fake-a", marks=[(0, "agent.sent", 1, "box2:d:1")]) | {"title": "Fix it"}
    world.lanes = {"box1": [mine], "box2": [theirs, hint], "box3": []}
    found = lanes()
    assert {x["ref"]: x["title"] for x in found["lanes"]} == {
        "box1/fake-a": "Fix it",  # nothing known here: what another machine read is kept
        "box2/fake-b": "Read the logs",
    }
    assert found["mark_res"] == 300 and found["kinds"] == {"x.here.ping": "P"}


def test_a_page_names_an_agent_as_its_own_machine_does(world):
    ref = "box2/fake-b"
    world.events = {
        "box1": [event("box1", 1, 10, ref)],
        "box2": [event("box2", 2, 20, ref)],
        "box3": [],
    }
    # here only the journal knows it, by what was sent to it; its machine has its record
    world.titles = {"box1": {ref: "Sent from here"}, "box2": {ref: "Its own name"}, "box3": {}}
    assert page().titles == {ref: "Its own name"}
