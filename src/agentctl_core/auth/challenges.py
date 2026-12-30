"""Server-side challenges, states and nonces: single use, short lived, memory only."""

from __future__ import annotations

import secrets
import threading
from collections import OrderedDict
from typing import Any

from agentctl_core.auth import client_key
from agentctl_core.kernel.clock import Clock, SystemClock

PER_CLIENT = 10


class ChallengeStore:
    def __init__(
        self,
        *,
        ttl: float = 120.0,
        max_items: int = 1000,
        per_client: int = PER_CLIENT,
        clock: Clock | None = None,
    ) -> None:
        self._ttl = ttl
        self._max_items = max_items
        self._per_client = per_client
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()
        self._records: OrderedDict[str, tuple[float, str, dict[str, Any]]] = OrderedDict()

    def put(self, record: dict[str, Any], *, client: str = "") -> str:
        """Keep a record with its purpose, origin and rp_id; returns the attempt id. With `client`
        (`LoginContext.client`) one address, or IPv6 /64, holds at most `per_client` records and
        then loses its own oldest, so that it cannot push out everybody else's."""
        attempt = secrets.token_urlsafe(16)
        who = client_key(client) if client else ""
        with self._lock:
            own = [a for a, (_, holder, _) in self._records.items() if who and holder == who]
            for oldest in own[: max(0, len(own) - self._per_client + 1)]:
                del self._records[oldest]
            while len(self._records) >= self._max_items:
                self._records.popitem(last=False)
            self._records[attempt] = (self._clock.monotonic() + self._ttl, who, dict(record))
        return attempt

    def take(self, attempt: str, *, purpose: str, origin: str, rp_id: str) -> dict[str, Any] | None:
        """Remove the record and return it only when it is unexpired and was made for these."""
        if not isinstance(attempt, str):
            return None
        with self._lock:
            expires, _, record = self._records.pop(attempt, (0.0, "", None))
        if record is None or self._clock.monotonic() >= expires:
            return None
        made_for = (record.get("purpose"), record.get("origin"), record.get("rp_id"))
        return record if made_for == (purpose, origin, rp_id) else None
