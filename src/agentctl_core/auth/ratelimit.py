"""Token buckets in memory, one per (key, category)."""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import RateLimited

# per minute
BASE_LIMITS: Mapping[str, int] = MappingProxyType(
    {
        "post": 30,
        "control": 10,
        "answer": 30,
        "start": 10,
        "kill": 5,
        "pair": 10,
        "pairfail": 20,
        "pairmake": 5,
        "authfail": 30,
        "upload": 6,
        "attach": 120,
        "outbox": 60,
        "seen": 60,
        "watch": 240,
        "grep": 30,
        "layout": 120,
        "group": 20,
        "settings": 20,
        "stream": 8,
    }
)
IDLE_AFTER = 120.0  # a bucket left this long is full again, so dropping it changes nothing


class RateLimiter:
    """Capacity is the per-minute number, refilled continuously."""

    def __init__(
        self,
        limits: Mapping[str, int],
        *,
        clock: Clock | None = None,
        max_keys: int = 20000,
    ) -> None:
        self._limits = dict(limits)
        self._clock = clock or SystemClock()
        self._max_keys = max_keys
        self._lock = threading.Lock()
        # (key, category) -> (tokens, time of last use), least recently used first
        self._buckets: OrderedDict[tuple[str, str], tuple[float, float]] = OrderedDict()

    def allow(self, key: str, categories: Sequence[str]) -> tuple[bool, int]:
        """Take one token from every category, or from none: (ok, seconds to wait)."""
        with self._lock:
            now = self._clock.monotonic()
            state: dict[str, float] = {}
            wait = 0
            for category in categories:
                capacity = self._limits[category]
                tokens, at = self._buckets.get((key, category), (float(capacity), now))
                tokens = min(float(capacity), tokens + max(0.0, now - at) * capacity / 60)
                state[category] = tokens
                if tokens < 1:
                    seconds = (1 - tokens) * 60 / capacity if capacity > 0 else 60
                    wait = max(wait, 1, math.ceil(seconds))
            for category, tokens in state.items():
                self._buckets[(key, category)] = (tokens - (0 if wait else 1), now)
                self._buckets.move_to_end((key, category))
            self._prune(now)
            return not wait, wait

    def check(self, key: str, categories: Sequence[str]) -> None:
        ok, wait = self.allow(key, categories)
        if not ok:
            raise RateLimited(wait)

    def _prune(self, now: float) -> None:
        if len(self._buckets) <= self._max_keys:
            return
        while self._buckets:
            oldest = next(iter(self._buckets.values()))
            if now - oldest[1] < IDLE_AFTER and len(self._buckets) <= self._max_keys:
                break
            self._buckets.popitem(last=False)
