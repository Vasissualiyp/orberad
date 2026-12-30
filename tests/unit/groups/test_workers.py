"""The background work of groups and of the dead records."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.groups import contrib, hub, store
from agentctl_core.hosts import fleet, node, sweep
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Actor, Agent
from agentctl_core.testing.agents import make_context

PERSON = Actor("web", human=True, via="click")
THERE = "box2/claude-there"
DAY = 24 * 3600.0
STOP = threading.Event()


@pytest.fixture
def world(tmp_path, monkeypatch, request):
    config = tmp_path / "actl" / "config"
    config.mkdir(parents=True)
    hub_name = getattr(request, "param", "box1")
    (config / "config.toml").write_text(f'[[hosts]]\nname = "box2"\n[fleet]\nhub = "{hub_name}"\n')
    clock = FakeClock()
    ctx = make_context(tmp_path, clock=clock)
    restore = records.use(ctx)
    calls: list = []

    def down(host, op, payload, timeout=20.0):
        calls.append(op)
        raise Refused("host_down", "box2 does not answer", host=host, status="timeout")

    monkeypatch.setattr(node, "call", down)
    yield SimpleNamespace(ctx=ctx, clock=clock, calls=calls)
    restore()


def box2(world, status: str | None = "ok", *recs: dict, **more) -> None:
    data = {"records": list(recs), "next_try": 1e12, **more}
    if status:
        data |= {"status": status, "polled_at": world.clock.now() if status == "ok" else 0.0}
    JsonStore(world.ctx.paths.cache_dir / "fleet" / "box2.json").write(data)


def stored(world) -> None:
    """An agent of box2 that was last seen a month ago."""
    box2(world)
    store.apply_local("new", PERSON, None, {"name": "lab"})
    known = {THERE: {"cwd": "/srv/app", "git_common": "", "parent": None}}
    old = iso(world.clock.now() - 30 * DAY)
    args = {"ids": [THERE], "group": "g-lab"}
    store.apply_local("set", PERSON, None, args, at=old, known=known)


@pytest.mark.parametrize(
    ("status", "more"), [("timeout", {}), ("unreachable", {}), (None, {}), ("ok", {"bad": 1})]
)
def test_gc_keeps_what_a_machine_that_did_not_answer_holds(world, status, more):
    stored(world)
    world.clock.advance(30 * DAY)
    box2(world, status, **more)
    contrib.gc_pass(STOP)
    assert THERE in store.view_local().assign


def test_gc_keeps_a_stale_and_an_unpolled_machine(world, monkeypatch):
    stored(world)
    world.clock.advance(30 * DAY)
    box2(world)
    world.clock.advance(fleet.STALE_S + 1)
    contrib.gc_pass(STOP)
    assert THERE in store.view_local().assign
    monkeypatch.setattr(fleet, "_polled", lambda conf: False)  # tmux = false
    contrib.gc_pass(STOP)
    assert THERE in store.view_local().assign


def test_gc_forgets_on_a_machine_that_answered(world):
    stored(world)
    world.clock.advance(30 * DAY)
    box2(world)
    contrib.gc_pass(STOP)
    assert THERE not in store.view_local().assign


@pytest.mark.parametrize("world", ["box2"], indirect=True)
def test_gc_pass_only_on_the_hub(world, monkeypatch):
    monkeypatch.setattr(store, "gc", lambda *a, **k: pytest.fail("not the hub"))
    contrib.gc_pass(STOP)


def test_gc_pass_swallows_a_down_host(world, monkeypatch):
    def down(**kwargs):
        raise Refused("host_down", "box2 does not answer", host="box2", status="timeout")

    monkeypatch.setattr(fleet, "snapshot", down)
    contrib.gc_pass(STOP)


@pytest.mark.parametrize("world", ["box2"], indirect=True)
def test_replay_pass_does_nothing_without_pending_moves(world):
    contrib.replay_pass(STOP)
    assert world.calls == []


@pytest.mark.parametrize("world", ["box2"], indirect=True)
def test_replay_pass_sends_pending_moves(world, monkeypatch):
    world.ctx.store.create(Agent("claude-one", "box1", "claude"))
    hub.apply("set", PERSON, None, ids=["box1/claude-one"], auto=True)
    assert hub.pending() == 1
    world.calls.clear()
    contrib.replay_pass(STOP)  # the call failed a moment ago: not asked again yet
    assert world.calls == []
    world.clock.advance(hub.RETRY_AFTER_FAIL_S + 1)
    contrib.replay_pass(STOP)  # still away: no error
    assert "groups.apply" in world.calls and hub.pending() == 1
    sent = []

    def up(host, op, payload, timeout=20.0):
        sent.append(op)
        return {"registry": {"rev": 1}, "gone": {}}

    monkeypatch.setattr(node, "call", up)
    world.clock.advance(hub.RETRY_AFTER_FAIL_S + 1)
    contrib.replay_pass(STOP)
    assert sent[0] == "groups.apply" and hub.pending() == 0


def test_passes_swallow_an_actl_error(world, monkeypatch):
    def fail(*args, **kwargs):
        raise Refused("planned", "no")

    monkeypatch.setattr(hub, "pending", fail)
    contrib.replay_pass(STOP)
    monkeypatch.setattr(sweep, "gc", fail)
    contrib.sweep_gc_pass(STOP)


def test_sweep_gc_pass_deletes_and_forgets_at_once(world, monkeypatch):
    store.apply_local("new", PERSON, None, {"name": "lab"})
    world.ctx.store.create(Agent("claude-old", "box1", "claude", cwd="/srv"))
    store.apply_local("set", PERSON, None, {"ids": ["box1/claude-old"], "group": "g-lab"})
    seen = []

    def gc(**kwargs):
        seen.append(kwargs)
        world.ctx.store.remove("claude-old")
        return ("box1/claude-old",)

    monkeypatch.setattr(sweep, "gc", gc)
    contrib.sweep_gc_pass(STOP)
    assert seen == [{"now": world.clock.now()}]
    assert hub.view().assign == {}  # not 14 days later


def test_workers_are_contributed_with_their_cadence():
    items: list = []
    api = SimpleNamespace(
        points=SimpleNamespace(contribute=lambda point, item: items.append((point, item))),
        on_ready=lambda fn: None,
    )
    contrib.Groups().register(api)
    workers = {w.id: (w.every, w.when) for point, w in items if point == "core.workers"}
    assert workers == {
        "groups-gc": (120.0, "watched"),
        "groups-replay": (30.0, "always"),
        "sweep-gc": (3600.0, "always"),
    }
