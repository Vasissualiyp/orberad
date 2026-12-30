"""The journal as the server's event source, and the workers that keep the streams fresh.

Every process writes what happens to the journal; in a server the tailer is the one that puts
those events on the bus, so each arrives once whoever wrote it.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from agentctl_core.kernel.clock import Clock
from agentctl_core.kernel.journal import Tailer
from agentctl_core.kernel.paths import Paths

POLL_S = 0.2


def pump(tailer: Tailer, bus: Any) -> int:
    """Publish the new journal lines; returns how many."""
    events = tailer.poll()
    for event in events:
        try:
            bus.publish(event)
        except ValueError:
            logging.getLogger("actl.web").debug("not an event name: %r", event.name)
    return len(events)


class Live:
    """The workers of the streams. The hub attaches itself when a server makes it."""

    def __init__(self, paths: Paths, bus: Any, clock: Clock | None = None) -> None:
        self.paths, self.bus, self.clock = paths, bus, clock
        self.hub: Any = None
        self.tailer: Tailer | None = None

    def attach(self, hub: Any) -> None:
        self.hub = hub

    def listen(self) -> None:
        """Note where the journal ends now: what is written after this is published. A server
        calls it before any worker starts, so that none of them writes unheard."""
        if self.tailer is None:
            self.tailer = Tailer(self.paths.journal_dir, start="end", clock=self.clock)

    def tail(self, stop: threading.Event) -> None:
        self.listen()
        while not stop.wait(POLL_S):
            pump(self.tailer, self.bus)

    def reconcile(self, stop: threading.Event) -> None:
        if self.hub is not None:
            self.hub.reconcile()

    def turns(self, stop: threading.Event) -> None:
        if self.hub is not None:
            self.hub.poll_turns()
