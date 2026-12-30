"""What plugins add to cards: the fields of `core.card_fields`, as every backend applies them."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable
from typing import Any

from agentctl_core.kernel.contrib import CardField
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Agent, Event

REMEMBER = 2000  # agents whose fields are kept
REFRESH_EVERY_S = 1.0  # at most one refresh a second per field
REFS_MAX = 500  # a refresh naming more refs refreshes every card


class CardFields:
    """Computes `card.x` additions once per revision of a record.

    A field that raises, takes longer than its budget or gives anything but a JSON object is left
    out of that card and logged. It is tried again when the record changes.
    """

    def __init__(
        self, items: Iterable[CardField] = (), *, clock: Callable[[], float] = time.perf_counter
    ) -> None:
        self._items = tuple(items)
        self._clock = clock
        self._lock = threading.Lock()
        self._known: OrderedDict[tuple[str, str], tuple[int, dict[str, Any]]] = OrderedDict()
        self._log = logging.getLogger("actl.web")

    def of(self, rec: Agent) -> dict[str, Any]:
        """{field id: value} for one agent."""
        if not self._items:
            return {}
        key = (rec.host, rec.key)
        with self._lock:
            known = self._known.get(key)
            if known is not None and known[0] == rec.rev:
                self._known.move_to_end(key)
                return dict(known[1])
        found = {}
        for item in self._items:  # not under the lock: this is a plugin's code
            value = self._value(item, rec)
            if value is not None:
                found[item.id] = value
        with self._lock:
            self._known[key] = (rec.rev, found)
            self._known.move_to_end(key)
            while len(self._known) > REMEMBER:
                self._known.popitem(last=False)
        return dict(found)

    def clear(self) -> None:
        with self._lock:
            self._known.clear()

    def forget(self, refs: Collection[str] | None) -> None:
        """Compute the fields of these agents ("host/key") again when next asked; None: all."""
        if refs is None:
            self.clear()
            return
        with self._lock:
            for host, key in [k for k in self._known if f"{k[0]}/{k[1]}" in refs]:
                del self._known[(host, key)]

    @property
    def items(self) -> tuple[CardField, ...]:
        return self._items

    def _value(self, item: CardField, rec: Agent) -> dict[str, Any] | None:
        started = self._clock()
        try:
            value = item.fn(rec)
            took = (self._clock() - started) * 1000
            if value is None:
                return None
            if not isinstance(value, dict):
                raise TypeError(f"not a dict: {type(value).__name__}")
            value = to_dict(value)
            json.dumps(value)  # a card that cannot be written would take the whole fleet along
        except Exception:
            self._log.exception("card field %s failed for %s", item.id, rec.key)
            return None
        if took > item.budget_ms:
            told = (item.id, rec.key, took, item.budget_ms)
            self._log.warning("card field %s skipped for %s: %.0f ms of %d", *told)
            return None
        return value


def refs_of(event: Event) -> frozenset[str] | None:
    """The agents a refresh event names in `data["refs"]`; None (all) when it names none, too
    many or something else."""
    refs = event.data.get("refs") if isinstance(event.data, dict) else None
    if not isinstance(refs, list) or len(refs) > REFS_MAX:
        return None
    if not all(isinstance(ref, str) for ref in refs):
        return None
    return frozenset(refs)


class Refresher:
    """Drops the cached values of card fields when their `refresh` event comes, then calls
    `changed(refs)`, coalescing to at most one refresh per field every REFRESH_EVERY_S."""

    def __init__(
        self,
        fields: Callable[[], CardFields],
        changed: Callable[[frozenset[str] | None], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        every_s: float = REFRESH_EVERY_S,
    ) -> None:
        self._fields, self._changed, self._clock, self._every = fields, changed, clock, every_s
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._pending: dict[str, set[str] | None] = {}
        self._timers: dict[str, threading.Timer] = {}

    def subscribe(self, bus: Any) -> list[Callable[[], None]]:
        """Subscribe to the refresh event of every field that has one; the unsubscribers."""
        undo = []
        for item in self._fields().items:
            if item.refresh:
                handler = self._handler(item.id)
                undo.append(bus.subscribe(item.refresh, handler, name=f"refresh-{item.id}"))
        return undo

    def _handler(self, field_id: str) -> Callable[[Event], None]:
        def handle(event: Event) -> None:
            self.note(field_id, refs_of(event))

        return handle

    def note(self, field_id: str, refs: frozenset[str] | None) -> None:
        with self._lock:
            if field_id in self._pending:
                known = self._pending[field_id]
                self._pending[field_id] = None if known is None or refs is None else known | refs
            else:
                self._pending[field_id] = None if refs is None else set(refs)
            wait = self._last.get(field_id, -self._every) + self._every - self._clock()
            if field_id in self._timers:
                return
            if wait > 0:
                timer = threading.Timer(wait, self.flush, (field_id,))
                timer.daemon = True
                self._timers[field_id] = timer
                timer.start()
                return
        self.flush(field_id)

    def flush(self, field_id: str) -> None:
        with self._lock:
            timer = self._timers.pop(field_id, None)
            if timer is not None:
                timer.cancel()  # does nothing to the timer that is calling this
            if field_id not in self._pending:
                return
            refs = self._pending.pop(field_id)
            self._last[field_id] = self._clock()
        found = None if refs is None else frozenset(refs)
        self._fields().forget(found)
        self._changed(found)

    def stop(self) -> None:
        with self._lock:
            timers, self._timers = list(self._timers.values()), {}
        for timer in timers:
            timer.cancel()
