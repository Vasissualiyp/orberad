"""Run the contributed background workers, each on its own daemon thread.

A worker with `every` is called once per pass and waits between passes. A worker without it
runs as a loop until it is told to stop, and is started again, later each time, if it fails.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from agentctl_core.kernel.clock import Clock, iso
from agentctl_core.kernel.contrib import Worker
from agentctl_core.kernel.points import Points

BACKOFF = (1.0, 2.0, 5.0, 10.0, 30.0)
HEALTHY_AFTER = 60.0  # a loop that ran this long before failing starts the backoff afresh
WATCH_POLL = 0.5  # how often a loop waiting for a watcher looks again


def _wait(stop: threading.Event, seconds: float) -> bool:
    return stop.wait(seconds)


@dataclass
class _State:
    worker: Worker
    state: str = "waiting"  # "running" | "waiting" | "backoff" | "done" | "stopped"
    restarts: int = 0
    last_error: str = ""
    last_run: str = ""
    thread: threading.Thread | None = field(default=None, repr=False)


class Supervisor:
    def __init__(
        self,
        points: Points,
        clock: Clock,
        log: logging.Logger,
        *,
        watched: Callable[[], bool] = lambda: False,
        on_change: Callable[[], None] = lambda: None,
        wait: Callable[[threading.Event, float], bool] = _wait,
    ) -> None:
        self._states = [_State(worker) for worker in points.items("core.workers")]
        self._clock, self._log = clock, log
        self._watched, self._on_change, self._wait = watched, on_change, wait
        self._stop = threading.Event()

    def start(self) -> None:
        for state in self._states:
            state.thread = threading.Thread(
                target=self._run, args=(state,), name=f"worker:{state.worker.id}", daemon=True
            )
            state.thread.start()

    def status(self) -> list[dict[str, Any]]:
        return [
            {
                "id": s.worker.id,
                "state": s.state,
                "restarts": s.restarts,
                "last_error": s.last_error,
                "last_run": s.last_run,
            }
            for s in self._states
        ]

    def stop(self, timeout: float = 2.0) -> None:
        """Ask every worker to stop and give them `timeout` seconds in all."""
        self._stop.set()
        deadline = self._clock.monotonic() + timeout
        for state in self._states:
            if state.thread is not None:
                state.thread.join(max(0.0, deadline - self._clock.monotonic()))
                if state.thread.is_alive():
                    self._log.warning("worker %s did not stop", state.worker.id)

    def _set(self, state: _State, value: str) -> None:
        state.state = value

    def _changed(self) -> None:
        try:
            self._on_change()
        except Exception:
            self._log.exception("cannot record the workers' status")

    def _allowed(self, worker: Worker) -> bool:
        if worker.when != "watched":
            return True
        try:
            return bool(self._watched())
        except Exception:
            self._log.exception("cannot tell whether anyone is watching")
            return False

    def _call(self, state: _State) -> bool:
        """One call of the worker; False when it raised."""
        self._set(state, "running")
        state.last_run = iso(self._clock.now())
        try:
            state.worker.run(self._stop)
        except (Exception, SystemExit) as error:
            state.last_error = str(error) or type(error).__name__
            self._log.exception("worker %s failed", state.worker.id)
            self._changed()
            return False
        return True

    def _run(self, state: _State) -> None:
        try:
            if state.worker.every is None:
                self._loop(state)
            else:
                self._every(state, state.worker.every)
        finally:
            if state.state != "done":
                state.state = "stopped"

    def _every(self, state: _State, every: float) -> None:
        while not self._stop.is_set():
            if self._allowed(state.worker):
                self._call(state)
            self._set(state, "waiting")
            self._wait(self._stop, every)

    def _loop(self, state: _State) -> None:
        failures = 0
        while not self._stop.is_set():
            if not self._allowed(state.worker):
                self._set(state, "waiting")
                self._wait(self._stop, WATCH_POLL)
                continue
            started = self._clock.monotonic()
            if self._call(state):
                if not self._stop.is_set():
                    self._set(state, "done")
                    self._changed()
                return
            if self._clock.monotonic() - started >= HEALTHY_AFTER:
                failures = 0
            state.restarts += 1
            self._set(state, "backoff")
            self._changed()
            self._wait(self._stop, BACKOFF[min(failures, len(BACKOFF) - 1)])
            failures += 1
