"""In-process publish/subscribe: each subscription has its own queue and thread."""

from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping

from agentctl_core.kernel import log
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.types import Event

EVENT_NAME = re.compile(r"[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)+\Z")


def _log() -> logging.Logger:
    return log.get("bus")  # not at import: the level comes from the environment


def _matches(pattern: str, name: str) -> bool:
    if pattern == "*":
        return True
    if pattern.endswith(".*"):
        return name.startswith(pattern[:-1])
    return name == pattern


class _Subscription:
    def __init__(self, bus: Bus, pattern: str, fn: Callable[[Event], None], name: str) -> None:
        self.pattern, self.fn, self.name = pattern, fn, name
        self.queue: deque[Event] = deque()
        self.busy = self.stopped = False
        self.counts = {"delivered": 0, "dropped": 0, "errors": 0, "slow": 0}
        self.ready = threading.Condition(bus._lock)
        self.bus = bus
        self.thread = threading.Thread(target=self._run, name=f"bus:{name}", daemon=True)

    def put(self, event: Event) -> None:  # the bus lock is held
        if len(self.queue) >= self.bus._queue_size:
            self.queue.popleft()
            self.counts["dropped"] += 1
        self.queue.append(event)
        self.ready.notify()

    def stop(self) -> None:  # the bus lock is held
        self.stopped = True
        self.queue.clear()
        self.ready.notify()

    def _run(self) -> None:
        while True:
            with self.bus._lock:
                while not self.queue and not self.stopped:
                    self.ready.wait()
                if self.stopped:
                    return
                event = self.queue.popleft()
                self.busy = True
            self._deliver(event)

    def _deliver(self, event: Event) -> None:
        started = time.monotonic()
        outcome = "delivered"
        try:
            self.fn(event)
        except BaseException:  # the thread must survive whatever a handler does
            outcome = "errors"
            _log().exception("subscriber %s failed on %s", self.name, event.name)
        elapsed = time.monotonic() - started
        slow = elapsed > self.bus._slow_s
        if slow:
            _log().warning("subscriber %s took %.1f s for %s", self.name, elapsed, event.name)
        with self.bus._lock:
            self.counts[outcome] += 1
            self.counts["slow"] += slow
            self.busy = False
            if not self.queue:
                self.bus._idle.notify_all()


class Bus:
    def __init__(self, *, queue_size: int = 1000, slow_s: float = 5.0) -> None:
        self._queue_size = max(queue_size, 1)
        self._slow_s = slow_s
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._subscriptions: list[_Subscription] = []
        self._closed = False

    def publish(self, event: Event) -> None:
        """Queue an Event for every matching subscriber; never waits for a handler."""
        if not isinstance(event.name, str) or not EVENT_NAME.match(event.name):
            raise ValueError(f"not an event name: {event.name!r}")
        if not event.ts:
            event = dataclasses.replace(event, ts=iso())
        with self._lock:
            for subscription in self._subscriptions:
                if _matches(subscription.pattern, event.name):
                    subscription.put(event)

    def subscribe(
        self, pattern: str, fn: Callable[[Event], None], *, name: str = ""
    ) -> Callable[[], None]:
        """Call fn for every event matching "a.b", "a.*" or "*"; returns the unsubscriber."""
        with self._lock:
            if self._closed:
                return lambda: None
            taken = {s.name for s in self._subscriptions}
            base = label = name or pattern
            number = 1
            while label in taken:
                number += 1
                label = f"{base}#{number}"
            subscription = _Subscription(self, pattern, fn, label)
            subscription.thread.start()
            self._subscriptions.append(subscription)

        def unsubscribe() -> None:
            with self._lock:
                if subscription in self._subscriptions:
                    self._subscriptions.remove(subscription)
                subscription.stop()
                self._idle.notify_all()

        return unsubscribe

    def drain(self, timeout: float = 5.0) -> bool:
        """Wait until every queue is empty and no handler runs; False on timeout."""
        with self._lock:
            return self._idle.wait_for(
                lambda: not any(s.queue or s.busy for s in self._subscriptions), timeout
            )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            stopping, self._subscriptions = self._subscriptions, []
            for subscription in stopping:
                subscription.stop()
            self._idle.notify_all()
        for subscription in stopping:
            if subscription.thread is not threading.current_thread():
                subscription.thread.join(1.0)

    @property
    def stats(self) -> Mapping[str, Mapping[str, int]]:
        with self._lock:
            return {s.name: dict(s.counts) for s in self._subscriptions}
