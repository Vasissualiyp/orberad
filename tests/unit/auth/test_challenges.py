from __future__ import annotations

import threading

import pytest

from agentctl_core.auth.challenges import ChallengeStore
from agentctl_core.kernel.clock import FakeClock

MADE_FOR = {"purpose": "login", "origin": "http://localhost:8790", "rp_id": "localhost"}


def test_taken_once() -> None:
    store = ChallengeStore()
    record = {**MADE_FOR, "state": 1}
    attempt = store.put(record)
    record["state"] = 2  # the store has its own copy
    assert store.take(attempt, **MADE_FOR) == {**MADE_FOR, "state": 1}
    assert store.take(attempt, **MADE_FOR) is None


@pytest.mark.parametrize(
    ("key", "other"),
    [("purpose", "step_up"), ("origin", "https://box1.example.com"), ("rp_id", "example.com")],
)
def test_made_for_something_else(key, other) -> None:
    store = ChallengeStore()
    attempt = store.put(MADE_FOR)
    assert store.take(attempt, **{**MADE_FOR, key: other}) is None
    assert store.take(attempt, **MADE_FOR) is None, "a wrong use uses it up"


def test_two_minutes() -> None:
    clock = FakeClock()
    store = ChallengeStore(clock=clock)
    early, late = store.put(MADE_FOR), store.put(MADE_FOR)
    clock.advance(119.9)
    assert store.take(early, **MADE_FOR)
    clock.advance(0.1)
    assert store.take(late, **MADE_FOR) is None


def test_full_drops_the_oldest() -> None:
    store = ChallengeStore(max_items=3)
    attempts = [store.put(MADE_FOR) for _ in range(4)]
    assert store.take(attempts[0], **MADE_FOR) is None
    assert all(store.take(a, **MADE_FOR) for a in attempts[1:])


def test_the_default_bound_is_a_thousand() -> None:
    store = ChallengeStore()
    first = store.put(MADE_FOR)
    for _ in range(1000):
        store.put(MADE_FOR)
    assert len(store._records) == 1000
    assert store.take(first, **MADE_FOR) is None


@pytest.mark.parametrize("attempt", ["", "unknown", None, 7, ["a"], {"a": 1}])
def test_unknown_or_not_text(attempt) -> None:
    store = ChallengeStore()
    store.put(MADE_FOR)
    assert store.take(attempt, **MADE_FOR) is None


def test_ids_are_random() -> None:
    store = ChallengeStore()
    attempts = {store.put(MADE_FOR) for _ in range(100)}
    assert len(attempts) == 100
    assert all(len(a) >= 22 for a in attempts)


def test_one_of_many_threads_gets_it() -> None:
    store = ChallengeStore()
    attempt = store.put(MADE_FOR)
    found: list = []
    threads = [
        threading.Thread(target=lambda: found.append(store.take(attempt, **MADE_FOR)))
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(found) == 8
    assert len([f for f in found if f]) == 1


def test_one_client_pushes_out_only_its_own() -> None:
    store = ChallengeStore(max_items=30, per_client=3)
    owner = store.put(MADE_FOR, client="192.0.2.1")
    own = [store.put(MADE_FOR, client=f"2001:db8:0:1::{n:x}") for n in range(1, 40)]
    neighbour = store.put(MADE_FOR, client="2001:db8:0:2::1")
    assert len(store._records) == 5
    assert [bool(store.take(a, **MADE_FOR)) for a in own] == [False] * 36 + [True] * 3
    assert store.take(owner, **MADE_FOR) and store.take(neighbour, **MADE_FOR)


def test_the_default_bound_of_a_client_is_ten() -> None:
    store = ChallengeStore()
    for _ in range(30):
        store.put(MADE_FOR, client="::ffff:192.0.2.1")
        store.put(MADE_FOR, client="192.0.2.1")
    assert len(store._records) == 10
