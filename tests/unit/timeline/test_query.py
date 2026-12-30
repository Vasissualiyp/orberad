from __future__ import annotations

import importlib
import json
import threading
from collections.abc import Iterator

import pytest

from agentctl_core.agents import records
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.types import Event
from agentctl_core.model.types import Agent, TimelineEvent
from agentctl_core.testing.agents import make_context
from agentctl_core.timeline.contrib import Timeline, index_pass, retention_pass

# `timeline.query` is the package's function; the module is wanted here.
query = importlib.import_module("agentctl_core.timeline.query")

BASE = 1_767_348_000.0  # 2026-01-02T10:00:00Z
WINDOW = (BASE - 100, BASE + 1000)
NOW = BASE + 500


@pytest.fixture(autouse=True)
def context(tmp_path) -> Iterator[records.Context]:
    ctx = make_context(tmp_path)
    restore = records.use(ctx)
    yield ctx
    restore()


def put(ctx, second: float, name: str = "agent.renamed", ref: str = "box1/fake-a", **data) -> None:
    data = data or {"name": f"n{second:g}"}
    ctx.journal.append(Event(name, data, scope=ref, ts=iso(BASE + second)))


def names(page) -> list[str]:
    return [e.data["name"] for e in page.events]


def bad(fn, *args, **kwargs) -> None:
    with pytest.raises(Refused) as error:
        fn(*args, **kwargs)
    assert error.value.code == "bad_request"


def test_scopes() -> None:
    scope = query.Scope
    assert query.parse_scope(None) == query.parse_scope("") == scope()
    assert query.parse_scope("box1/fake-a") == scope(ref="box1/fake-a")
    assert query.parse_scope("host:box2") == scope(host="box2")
    members = {"g-a": ["box1/fake-a"], "g-none": [], "g-big": ["box1/x"] * 1001}.__getitem__
    assert query.parse_scope("group:g-a", members=members) == scope(refs=("box1/fake-a",))
    assert query.parse_scope("group:g-none", members=members) == scope(refs=())
    bad(query.parse_scope, "group:g-big", members=members)
    for text in ("group:g-a", "group:", "host:", "host:a b", "box1", "box1/", "a/b/c", "x:y"):
        bad(query.parse_scope, text)


def test_windows() -> None:
    now = BASE
    assert query.parse_window(None, None, now=now) == (now - 86400, now)
    assert query.parse_window("2026-01-02T09:00:00Z", None, now=now) == (now - 3600, now)
    assert query.parse_window(str(now - 10), "2026-01-02T12:00:00+02:00", now=now) == (
        now - 10,
        now,
    )
    assert query.parse_window(None, str(now + 9999), now=now)[1] == now + 60
    for start, end in (
        ("yesterday", None),
        ("nan", None),
        (str(now), str(now)),
        (str(now + 120), None),
        (str(now - 401 * 86400), None),
    ):
        bad(query.parse_window, start, end, now=now)


def test_the_cursor_round_trips() -> None:
    t = parse("2026-01-02T10:00:00.123457+00:00")
    cursor = query.encode_cursor(t, "box1:2026-01-02:5")
    assert query.decode_cursor(cursor) == (t, "box1:2026-01-02:5")
    assert query.decode_cursor("") is None
    for text in ("5", "x|y", "5|", "nan|a"):
        bad(query.decode_cursor, text)


def test_pages_are_newest_first_without_repeats(context) -> None:
    for n in range(25):
        put(context, n // 3)  # several of one moment
    seen, cursor = [], ""
    while True:
        page = query.local_page(query.Scope(), WINDOW, None, 4, cursor)
        seen += [e.id for e in page.events]
        assert page.stale == () and bool(page.cursor) == page.more
        cursor = page.cursor
        if not page.more:
            break
    assert len(seen) == len(set(seen)) == 25
    assert seen == sorted(seen, key=lambda i: int(i.rsplit(":", 1)[1]), reverse=True)
    assert page.start == iso(WINDOW[0]) and page.end == iso(WINDOW[1])


def test_filters(context) -> None:
    put(context, 1)
    put(context, 2, ref="box1/fake-b")
    put(context, 3, "agent.sent", ref="box1/fake-b", text="hi")
    put(context, 2000)
    everything = query.local_page(query.Scope(), WINDOW, None)
    assert len(everything.events) == 3 and isinstance(everything.events[0], TimelineEvent)
    assert all(e.group is None for e in everything.events)
    scope = query.Scope(refs=("box1/fake-b",))
    assert [e.kind for e in query.local_page(scope, WINDOW, None).events] == [
        "agent.sent",
        "agent.renamed",
    ]
    assert len(query.local_page(scope, WINDOW, ["agent.sent"]).events) == 1
    assert query.local_page(query.Scope(host="box2"), WINDOW, None).events == ()
    assert names(query.local_page(query.Scope(ref="box1/fake-a"), WINDOW, None)) == ["n1"]


def test_lanes(context) -> None:
    put(context, 1, "agent.changed", **{"from": "idle", "to": "working"})
    put(context, 2, "agent.sent", text="hi")
    found = query.local_lanes(query.Scope(), WINDOW, now=NOW)
    assert found["stale"] == [] and found["end"] == WINDOW[1]
    (lane,) = found["lanes"]
    assert lane["ref"] == "box1/fake-a" and lane["segs"][-1][2] == "working"
    assert [m[1:3] for m in lane["marks"]] == [["agent.sent", 1]]
    assert json.dumps(found)


def test_lanes_say_when_the_history_of_the_scope_began_whatever_the_window(context) -> None:
    assert query.local_lanes(query.Scope(), WINDOW, now=NOW)["since"] is None
    put(context, -5000, "agent.sent", text="long ago")
    put(context, 2, "agent.sent", ref="box1/fake-b", text="hi")
    found = query.local_lanes(query.Scope(), WINDOW, now=NOW)
    assert found["since"] == pytest.approx(BASE - 5000)
    only_b = query.local_lanes(query.Scope(ref="box1/fake-b"), WINDOW, now=NOW)
    assert only_b["since"] == pytest.approx(BASE + 2)


def test_a_start_gives_a_lane_and_a_removal_ends_it(context) -> None:
    put(context, -150, "agent.added", ref="box1/fake-early", to="working")
    put(context, -140, "agent.removed", ref="box1/fake-early")  # gone before the window: no lane
    put(context, 1, "agent.added", ref="box1/fake-quiet", to="working")  # never changed its state
    put(context, 2, "agent.added", ref="box1/fake-old")  # a line from before starts said the state
    put(context, 3, "agent.added", ref="box1/fake-gone", to="idle")
    put(context, 4, "agent.changed", ref="box1/fake-gone", **{"from": "idle", "to": "working"})
    put(context, 300, "agent.removed", ref="box1/fake-gone")  # removed without going dead
    found = {
        lane["ref"]: lane for lane in query.local_lanes(query.Scope(), WINDOW, now=NOW)["lanes"]
    }
    assert set(found) == {"box1/fake-quiet", "box1/fake-old", "box1/fake-gone"}
    assert [s[2] for s in found["box1/fake-quiet"]["segs"]] == ["working"]
    assert (
        found["box1/fake-quiet"]["segs"][-1][0] + found["box1/fake-quiet"]["segs"][-1][1] == 600
    )  # now
    assert [s[2] for s in found["box1/fake-old"]["segs"]] == ["idle"]
    gone = found["box1/fake-gone"]["segs"]
    assert gone[-1][2] == "working" and gone[-1][0] + gone[-1][1] <= 410  # ends at the removal
    assert "agent.removed" in [m[1] for m in found["box1/fake-gone"]["marks"]]


def big(context, lines: int) -> None:
    directory = context.paths.journal_dir
    with (directory / "2026-01-02.jsonl").open("w") as handle:
        for n in range(lines):
            line = {"v": 1, "ts": iso(BASE + n / 1000), "name": "agent.renamed",
                    "scope": "box1/fake-a", "data": {"name": f"n{n}"}}  # fmt: skip
            handle.write(json.dumps(line) + "\n")


def test_a_long_journal_is_read_to_its_end(context) -> None:
    big(context, 50_000)
    seen: list = []
    page = query.local_page(
        query.Scope(), WINDOW, None, 1, budget_s=30, progress=lambda *a: seen.append(a)
    )
    assert names(page) == ["n49999"] and page.stale == ()


def test_a_short_budget_answers_and_says_it_is_behind(context) -> None:
    big(context, 50_000)
    page = query.local_page(query.Scope(), WINDOW, None, 1, budget_s=0.05)
    assert page.stale == ("box1",) and len(page.events) == 1 and names(page) != ["n49999"]
    lanes = query.local_lanes(query.Scope(), WINDOW, now=NOW, budget_s=0.001)
    assert lanes["stale"] == ["box1"]


def test_progress_counts_lines(context, monkeypatch: pytest.MonkeyPatch) -> None:
    big(context, 6000)
    index = query.open_index()
    clock = iter(range(0, 10_000))
    from agentctl_core.timeline import index as module

    monkeypatch.setattr(module.time, "monotonic", lambda: float(next(clock)))
    seen: list = []
    assert index.catch_up_to_end(
        context.paths.journal_dir,
        query.derive_ctx(),
        budget_s=1000,
        progress=lambda *a: seen.append(a),
    )
    assert seen and seen[0][1] == 6000 and seen[-1][0] == 6000


def test_damage_found_while_answering_is_repaired(context) -> None:
    put(context, 1)
    index = query.open_index()
    real = index.events

    def damaged_once(**kwargs):
        index.events = real
        index.resets += 1
        return []

    index.events = damaged_once
    found, stale = query._current(index, lambda: index.events(start=0, end=2e9), 2.0, None)
    assert len(found) == 1 and stale == []


def test_wal_setting(context) -> None:
    (context.paths.state_dir / "settings.json").write_text(
        '{"v":1,"items":{"timeline":{"wal":false}}}'
    )
    assert query.open_index()._wal is False


def test_the_contributor_and_its_workers(context, tmp_path) -> None:
    put(context, 1)
    config = Config(None)
    booted = boot([CorePoints(), Timeline()], paths=context.paths, config=config)
    points = booted.points
    assert [w.id for w in points.items("core.workers")] == ["timeline-index", "timeline-retention"]
    assert [o.op for o in points.items("core.node_ops")] == ["journal"]
    assert [(s.owner, s.scope) for s in points.items("core.settings")] == [("timeline", "server")]
    (command,) = points.items("core.cli")
    assert (command.name, command.inside_agent) == ("history", "allow")
    booted.bus.close()

    stop = threading.Event()
    index_pass(stop)
    assert not query.open_index().behind(context.paths.journal_dir)
    retention_pass(stop)
    assert query.open_index().meta("retention_at")


def test_plugin_kinds_reach_the_index(context) -> None:
    from agentctl_core.kernel.contrib import TimelineKind

    class Plugin:
        id = owner = "sample"

        def register(self, api) -> None:
            fields = {"properties": {"n": {"type": "integer"}}}
            api.points.contribute("core.timeline_kinds", TimelineKind("x.sample.ping", fields))

    booted = boot([CorePoints(), Timeline(), Plugin()], paths=context.paths, config=Config(None))
    put(context, 1, "x.sample.ping", n=4)
    (event,) = query.local_page(query.Scope(), WINDOW, None).events
    assert event.kind == "x.sample.ping" and event.data == {"n": 4}
    query.PLUGIN_KINDS.clear()
    booted.bus.close()


def test_an_agent_is_named_after_its_record_is_gone(context) -> None:
    context.store.create(Agent(key="fake-a", kind="fake", host="box1", task="Sort the index."))
    put(context, 1, "agent.sent", ref="box1/fake-b", text="Read the old logs. Then stop.")
    put(context, 2, "agent.sent", ref="box1/fake-b", text="and again")
    put(context, 3, "agent.removed", ref="box1/fake-c", title="Bisect the start")
    renamed = Event("agent.renamed", {"name": "keeper"}, scope="box1/fake-d", ts=iso(BASE + 4))
    context.journal.append(renamed)
    put(context, 5, "agent.sent", ref="box1/fake-d", text="hello there everyone")
    put(context, 6, "agent.uploaded", ref="box1/fake-e", bytes=12)
    window = (BASE - 100, parse("2100-01-01T00:00:00Z"))
    expected = {
        "box1/fake-b": "Read the old logs",
        "box1/fake-c": "Bisect the start",
        "box1/fake-d": "keeper",
    }
    page = query.local_page(query.Scope(), window, ["agent.sent", "agent.removed"])
    assert page.titles == expected
    page = query.local_page(query.Scope(ref="box1/fake-a"), window, None)
    assert page.titles == {"box1/fake-a": "Sort the index"}
    context.store.remove("fake-a")  # the removal writes the title into the journal
    lanes = query.local_lanes(query.Scope(), window, now=window[1])["lanes"]
    assert {x["ref"]: x["title"] for x in lanes}["box1/fake-a"] == "Sort the index"
