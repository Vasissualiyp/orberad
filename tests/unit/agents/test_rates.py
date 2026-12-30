from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentctl_core.agents import rates, records
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import RateLimited
from agentctl_core.testing.agents import make_context

NOON = datetime(2026, 1, 2, 12, tzinfo=UTC).timestamp()


@pytest.fixture
def clock(tmp_path: Path):
    clock = FakeClock(NOON)
    restore = records.use(make_context(tmp_path, clock=clock))
    yield clock
    restore()


def _refused(kind: str, who: str = "a", other: str = "") -> int:
    with pytest.raises(RateLimited) as refused:
        rates.take(kind, who, other)
    return refused.value.retry_after


def test_pair_six_per_ten_minutes(clock: FakeClock) -> None:
    for _ in range(6):
        rates.take("pair", "a", "b")
    _refused("pair", "a", "b")
    rates.take("pair", "a", "c")  # another receiver has its own count
    rates.take("pair", "b", "a")
    for _ in range(40):
        rates.take("send", "a")
    _refused("send")


def test_retry_after_value(clock: FakeClock) -> None:
    rates.take("pair", "a", "b")
    clock.advance(100)
    for _ in range(5):
        rates.take("pair", "a", "b")
    assert _refused("pair", "a", "b") == 500


def test_window_slides(clock: FakeClock) -> None:
    for _ in range(3):
        rates.take("sweep", "a")
        clock.advance(1000)
    assert _refused("sweep") == 600
    clock.advance(600)
    rates.take("sweep", "a")
    assert _refused("sweep") == 1000


def test_start_cap_off_by_default_and_per_day(clock: FakeClock) -> None:
    for _ in range(100):
        rates.take_start(0)
    rates.take_start(2)
    rates.take_start(2)
    with pytest.raises(RateLimited) as refused:
        rates.take_start(2)
    assert refused.value.retry_after == 12 * 3600
    clock.advance(12 * 3600)
    rates.take_start(2)
    clock.advance(10 * 86400)
    rates.take_start(2)
    assert list(rates._store().read()["starts"]) == ["2026-01-13"]


def test_keys_capped(clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rates, "KEYS_MAX", 3)
    for who in "abcde":
        rates.take("kill", who)
        clock.advance(1)
    assert sorted(rates._store().read()["hits"]) == ["kill:c", "kill:d", "kill:e"]


def test_a_plugin_counter_keeps_its_own_window(clock: FakeClock) -> None:
    for _ in range(3):
        rates.take_named("jobs.poll", "box1/claude-a", 3, 60)
    with pytest.raises(RateLimited) as refused:
        rates.take_named("jobs.poll", "box1/claude-a", 3, 60)
    assert refused.value.retry_after == 60
    rates.take_named("jobs.poll", "box1/claude-b", 3, 60)  # another key
    rates.take("send", "a")  # a core kind beside it keeps its hits
    clock.advance(61)
    rates.take_named("jobs.poll", "box1/claude-a", 3, 60)
    for bad in (("poll", "k", 1, 60), ("jobs.poll", "", 1, 60), ("jobs.poll", "k", 0, 60)):
        with pytest.raises(ValueError):
            rates.take_named(*bad)
