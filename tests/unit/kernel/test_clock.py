import time

import pytest

from agentctl_core.kernel.clock import FakeClock, SystemClock, iso, parse


def test_fake_clock_sleeps_without_waiting():
    clock = FakeClock(100.0)
    started, before = time.monotonic(), clock.monotonic()
    clock.sleep(3600)
    clock.advance(1)
    assert time.monotonic() - started < 1
    assert clock.now() == 3701.0 and clock.monotonic() - before == 3601


def test_system_clock():
    clock = SystemClock()
    assert abs(clock.now() - time.time()) < 5
    before = clock.monotonic()
    clock.sleep(-1)
    assert clock.monotonic() >= before


def test_iso_and_parse():
    assert iso(0) == "1970-01-01T00:00:00+00:00"
    assert iso(clock=FakeClock(1.5)) == "1970-01-01T00:00:01.500000+00:00"
    assert parse(iso(1_900_000_000.25)) == 1_900_000_000.25
    assert parse("1970-01-01T00:00:10") == 10.0
    assert parse("1970-01-01T00:00:10Z") == 10.0
    assert parse(iso()) > 0


@pytest.mark.parametrize("bad", ["", None, "soon", 5])
def test_parse_of_nothing_is_zero(bad):
    assert parse(bad) == 0.0
