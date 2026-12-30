"""CardField.refresh: a plugin's event computes card fields again without a record change."""

from __future__ import annotations

import threading

import pytest

from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.contrib import CardField
from agentctl_core.kernel.corepoints import define_core_points
from agentctl_core.kernel.errors import PointError
from agentctl_core.kernel.points import Points
from agentctl_core.model.types import Agent, Event
from agentctl_core.web.cardfields import REFS_MAX, CardFields, Refresher, refs_of
from agentctl_core.web.realbackend import AgentsBackend


def agent(key: str) -> Agent:
    return Agent(v=1, rev=1, key=key, host="box1", kind="fake")


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def counting(state: dict[str, int]) -> CardField:
    def fn(rec: Agent) -> dict[str, int]:
        return {"topic": state.get(rec.key, 0)}

    return CardField("topics.name", fn, refresh="topics.changed")


def test_refs_of_an_event() -> None:
    assert refs_of(Event("topics.changed", {"refs": ["box1/a"]})) == {"box1/a"}
    assert refs_of(Event("topics.changed", {})) is None
    assert refs_of(Event("topics.changed", {"refs": "box1/a"})) is None
    assert refs_of(Event("topics.changed", {"refs": [1]})) is None
    many = [f"box1/a{n}" for n in range(REFS_MAX + 1)]
    assert refs_of(Event("topics.changed", {"refs": many})) is None
    assert refs_of(Event("topics.changed", {"refs": many[:-1]})) == set(many[:-1])


def test_forget_drops_only_the_named_agents() -> None:
    state = {"a": 1, "b": 1}
    fields = CardFields([counting(state)])
    assert fields.of(agent("a")) == fields.of(agent("b")) == {"topics.name": {"topic": 1}}
    state.update(a=2, b=2)
    fields.forget({"box1/a"})
    assert fields.of(agent("a")) == {"topics.name": {"topic": 2}}
    assert fields.of(agent("b")) == {"topics.name": {"topic": 1}}
    fields.forget(None)
    assert fields.of(agent("b")) == {"topics.name": {"topic": 2}}


def test_refreshes_are_coalesced_to_one_a_second() -> None:
    state = {"a": 1}
    fields = CardFields([counting(state)])
    told: list[frozenset[str] | None] = []
    clock = Clock()
    refresher = Refresher(lambda: fields, told.append, clock=clock, every_s=1.0)
    refresher.note("topics.name", frozenset({"box1/a"}))
    assert told == [{"box1/a"}]
    clock.now += 0.2
    refresher.note("topics.name", frozenset({"box1/b"}))
    refresher.note("topics.name", frozenset({"box1/c"}))
    assert told == [{"box1/a"}]  # waits for the rest of the second
    refresher.flush("topics.name")  # what the timer does
    assert told == [{"box1/a"}, {"box1/b", "box1/c"}]
    clock.now += 0.1
    refresher.note("topics.name", frozenset({"box1/a"}))
    refresher.note("topics.name", None)
    refresher.flush("topics.name")
    assert told[-1] is None
    refresher.stop()


def test_a_published_event_reaches_the_backends_subscribers() -> None:
    bus = Bus()
    backend = AgentsBackend(bus)
    state = {"a": 1}
    backend.card_fields = CardFields([counting(state)])
    seen: list[Event] = []
    done = threading.Event()

    def listener(event: Event) -> None:
        seen.append(event)
        done.set()

    unsubscribe = backend.subscribe(listener)
    undo = Refresher(lambda: backend.card_fields, backend.cards_changed).subscribe(bus)
    try:
        assert backend.card_fields.of(agent("a")) == {"topics.name": {"topic": 1}}
        state["a"] = 5
        bus.publish(Event("topics.changed", {"refs": ["box1/a"]}))
        assert done.wait(5)
        assert seen[-1].name == "agent.cards" and seen[-1].data == {"refs": ["box1/a"]}
        assert backend.card_fields.of(agent("a")) == {"topics.name": {"topic": 5}}
    finally:
        for step in undo:
            step()
        unsubscribe()
        bus.close()


def test_a_plugin_refreshes_on_its_own_events_only() -> None:
    points = Points()
    define_core_points(points)
    mine = CardField("topics.name", lambda rec: None, refresh="topics.changed")
    points.contribute("core.card_fields", mine, owner="topics")
    theirs = CardField("topics.other", lambda rec: None, refresh="agent.changed")
    with pytest.raises(PointError, match="topics"):
        points.contribute("core.card_fields", theirs, owner="topics")
