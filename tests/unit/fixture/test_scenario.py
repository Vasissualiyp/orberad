"""Time: the scripted story, step and the real clock."""

from __future__ import annotations

import time

from agentctl_core.kernel.clock import FakeClock
from agentctl_core.web.fixture import FixtureBackend, build
from agentctl_core.web.fixture.data import KEYS
from agentctl_core.web.fixture.scenario import (
    FILLER_EVENT,
    NEW_AGENT,
    RENAMED,
    STORY,
    ScaledClock,
    Schedule,
)

NAMES = [name for _, name, _, _ in STORY]


def word(b: FixtureBackend, key: str) -> str:
    return b.agent(key).card.word


def test_story_in_order_with_its_names() -> None:
    b = FixtureBackend()
    assert b.step(60) == NAMES
    assert b.step(60) == []
    assert b.now() == 1_900_000_120.0


def test_the_stream_arrives_in_chunks_under_one_turn() -> None:
    b = FixtureBackend()
    seen = []
    for seconds in (6, 2, 2):
        b.step(seconds)
        seen.append(b.transcript(KEYS["stream"]).turns[-1])
    assert len({t.id for t in seen}) == 1
    assert len(seen[0].text) < len(seen[1].text) < len(seen[2].text)
    assert word(b, KEYS["stream"]) == "done"


def test_permission_cycle_new_agent_host_and_group() -> None:
    b = FixtureBackend()
    events = []
    b.subscribe(events.append)
    b.step(13)
    assert word(b, KEYS["parent"]) == "needs_permission"
    b.step(3)
    assert NEW_AGENT in [c.key for c in b.fleet().cards]
    b.step(8)
    assert word(b, KEYS["parent"]) == "working"
    b.step(10)
    assert word(b, KEYS["parent"]) == "done"
    host = lambda: next(h for h in b.fleet().hosts if h.name == "box2")  # noqa: E731
    assert not host().up
    b.step(12)
    assert host().up
    b.step(10)
    assert next(g for g in b.fleet().groups if g.id == "g-docs").name == RENAMED
    names = [e.name for e in events]
    for wanted in ("agent.changed", "agent.added", "host.down", "host.up", "group.changed"):
        assert wanted in names


def test_an_agent_a_person_killed_is_left_alone() -> None:
    from agentctl_core.model.types import Actor

    b = FixtureBackend()
    since = b.agent(KEYS["parent"]).card
    args = {"expect_since": since.state_since, "confirm_sid": since.sid}
    b.act(since.ref, "kill", args, Actor("web", human=True, via="click"))
    assert b.step(60) == NAMES
    assert word(b, KEYS["parent"]) == "dead"


def test_single_steps_go_on_past_the_end_and_change_a_card() -> None:
    b = FixtureBackend()
    assert b.step(steps=3) == NAMES[:3]
    applied = b.step(steps=len(NAMES) - 3 + 600)
    assert applied[len(NAMES) - 3 :] == ["filler"] * 600
    events = []
    b.subscribe(events.append)
    before = b.fleet()
    b.step(steps=1)
    after = b.fleet()
    assert after.rev > before.rev and after.cards != before.cards
    assert [e.name for e in events] == [FILLER_EVENT, "agent.changed"]


def test_reset_starts_over_with_new_events_and_cursors() -> None:
    b = FixtureBackend()
    cursor = b.transcript(KEYS["stream"]).cursor
    b.step(100)
    rev = b.fleet().rev
    events = []
    b.subscribe(events.append)
    b.reset()
    assert NEW_AGENT not in [c.key for c in b.fleet().cards]
    assert b.fleet().rev > rev
    assert {"agent.removed", "agent.added"} <= {e.name for e in events}
    assert b.transcript(KEYS["stream"], since=cursor).reset
    b.reset(-1)
    assert b.fleet().cards == ()


def test_a_subscriber_may_call_back_and_a_failing_one_does_not_stop_others() -> None:
    b = FixtureBackend()
    seen: list[str] = []

    def broken(event: object) -> None:
        raise ValueError("no")

    b.subscribe(broken)
    b.subscribe(lambda e: seen.append(b.fleet().epoch))
    b.step(6)
    assert seen


def test_scaled_clock() -> None:
    ticks = [100.0]
    clock = ScaledClock(1000.0, speed=10.0, monotonic=lambda: ticks[0])
    ticks[0] += 1.0
    assert clock.now() == 1010.0
    clock.advance(5)
    assert clock.now() == 1015.0


def test_real_clock_applies_what_is_due_on_tick() -> None:
    ticks = [0.0]
    b = FixtureBackend(clock=ScaledClock(1_900_000_000.0, 10.0, lambda: ticks[0]))
    assert b.tick() == []
    ticks[0] = 1.0
    assert b.tick() == ["stream.1", "stream.2", "stream.3"]


def test_the_ticker_thread_runs_the_story() -> None:
    b = FixtureBackend(clock=ScaledClock(1_900_000_000.0, 1000.0))
    b.start_ticking(every=0.01)
    try:
        deadline = time.monotonic() + 10
        while len(b.schedule):
            assert time.monotonic() < deadline
            time.sleep(0.01)
    finally:
        b.close()


def test_schedule_keeps_the_order_of_equal_times() -> None:
    schedule = Schedule()
    for name in ("a", "b"):
        schedule.add(1.0, name, lambda: None)
    assert schedule.pop(0.5) is None
    assert [schedule.pop()[1], schedule.pop()[1]] == ["a", "b"]


def test_build() -> None:
    b, contributor = build(seed=-1, clock="manual")
    assert contributor.backend is b and isinstance(b.clock, FakeClock)
    assert build(clock="real", speed=2.0)[0].clock.now() >= 1_900_000_000.0
    assert b.epoch != build(seed=-1)[0].epoch
