"""Time behind an interface, so that time logic can be tested without waiting."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float: ...  # epoch seconds

    def monotonic(self) -> float: ...

    def sleep(self, s: float) -> None: ...


class SystemClock:
    def now(self) -> float:
        return time.time()

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        time.sleep(max(s, 0.0))


class FakeClock:
    """For tests: sleep() advances the time instead of waiting."""

    def __init__(self, start: float = 1_900_000_000.0) -> None:
        self._now = float(start)
        self._monotonic = 0.0

    def now(self) -> float:
        return self._now

    def monotonic(self) -> float:
        return self._monotonic

    def sleep(self, s: float) -> None:
        self.advance(max(s, 0.0))

    def advance(self, s: float) -> None:
        self._now += s
        self._monotonic += s


def iso(t: float | None = None, clock: Clock | None = None) -> str:
    """ISO-8601 UTC with offset; t defaults to the clock's (else the system's) now."""
    if t is None:
        t = clock.now() if clock else time.time()
    return datetime.fromtimestamp(t, UTC).isoformat()


def parse(ts: str | None) -> float:
    """Epoch seconds of an ISO-8601 time (no offset means UTC); 0.0 when empty or invalid."""
    if not ts:
        return 0.0
    try:
        parsed = datetime.fromisoformat(ts)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0.0
