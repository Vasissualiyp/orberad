from __future__ import annotations

import pytest

from agentctl_core.auth.ratelimit import BASE_LIMITS, RateLimiter
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import RateLimited


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def test_base_limits() -> None:
    assert BASE_LIMITS["post"] == 30 and BASE_LIMITS["pairfail"] == 20
    assert len(BASE_LIMITS) == 19
    with pytest.raises(TypeError):
        BASE_LIMITS["post"] = 1  # type: ignore[index]


def test_several_agents_can_be_answered_in_a_row(clock) -> None:
    limiter = RateLimiter(BASE_LIMITS, clock=clock)
    assert [limiter.allow("k", ["post", "answer"])[0] for _ in range(31)] == [True] * 30 + [False]
    clock.advance(2)
    assert limiter.allow("k", ["post", "answer"]) == (True, 0)


def test_bucket_math(clock) -> None:
    limiter = RateLimiter({"a": 6}, clock=clock)
    assert [limiter.allow("k", ["a"])[0] for _ in range(6)] == [True] * 6
    assert limiter.allow("k", ["a"]) == (False, 10)
    clock.advance(4)
    assert limiter.allow("k", ["a"]) == (False, 6)
    clock.advance(6)
    assert limiter.allow("k", ["a"]) == (True, 0)
    assert limiter.allow("other", ["a"]) == (True, 0)
    clock.advance(3600)
    assert [limiter.allow("k", ["a"])[0] for _ in range(7)].count(True) == 6


def test_all_or_nothing(clock) -> None:
    limiter = RateLimiter({"a": 60, "b": 1}, clock=clock)
    assert limiter.allow("k", ["a", "b"]) == (True, 0)
    assert limiter.allow("k", ["a", "b"]) == (False, 60)
    assert [limiter.allow("k", ["a"])[0] for _ in range(60)].count(True) == 59


def test_zero_and_unknown(clock) -> None:
    limiter = RateLimiter({"none": 0}, clock=clock)
    assert limiter.allow("k", ["none"]) == (False, 60)
    with pytest.raises(KeyError):
        limiter.allow("k", ["nope"])


def test_check_raises(clock) -> None:
    limiter = RateLimiter({"a": 1}, clock=clock)
    limiter.check("k", ["a"])
    with pytest.raises(RateLimited) as limited:
        limiter.check("k", ["a"])
    assert limited.value.retry_after == 60


def test_idle_keys_are_pruned(clock) -> None:
    limiter = RateLimiter({"a": 6}, clock=clock, max_keys=3)
    for key in "abc":
        limiter.allow(key, ["a"])
    clock.advance(121)
    limiter.allow("d", ["a"])
    assert [key for key, _ in limiter._buckets] == ["d"]


def test_never_more_than_max_keys(clock) -> None:
    limiter = RateLimiter({"a": 1}, clock=clock, max_keys=10)
    for i in range(1000):
        limiter.allow("busy", ["a"])
        limiter.allow(str(i), ["a"])
    assert len(limiter._buckets) == 10
    assert not limiter.allow("busy", ["a"])[0], "a key in use keeps its state"
