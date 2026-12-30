"""The extra agents of a crowded fixture."""

from __future__ import annotations

import pytest

from agentctl_core.web.fixture import Fixture, FixtureBackend, agent_refs


def cards(backend: FixtureBackend) -> dict:
    return {c.ref: c for c in backend.fleet(all=True).cards}


def test_a_crowd_is_added_to_the_usual_agents() -> None:
    plain, crowded = cards(FixtureBackend(0)), cards(FixtureBackend(0, crowd=34))
    assert set(agent_refs().values()) <= set(crowded)
    assert {ref: crowded[ref].title for ref in plain} == {r: c.title for r, c in plain.items()}
    extra = [c for ref, c in crowded.items() if ref not in plain]
    subagents = [c for c in extra if not c.main]
    assert len(extra) - len(subagents) == 34 and len(subagents) == 6
    assert {c.host for c in extra} == {"box1", "box2"}
    assert {c.group_id for c in extra} == {"g-demo-project", "g-docs", None}
    words = {c.word for c in extra}
    assert words == {"idle", "working"}, "quiet: what is done has been seen"
    assert all(c.parent in crowded for c in subagents)


def test_the_crowd_follows_the_seed_and_survives_a_reset() -> None:
    first = FixtureBackend(3, crowd=10)
    again = FixtureBackend(3, crowd=10)
    assert list(cards(first)) == list(cards(again))
    assert [c.state_since for c in cards(first).values()] == [
        c.state_since for c in cards(again).values()
    ]
    before = len(cards(first))
    first.reset()
    assert len(cards(first)) == before
    assert not cards(FixtureBackend(-1, crowd=10))


def test_a_negative_crowd_is_refused() -> None:
    with pytest.raises(ValueError):
        Fixture(crowd=-1)
