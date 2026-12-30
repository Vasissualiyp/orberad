import logging
import threading
import time

import pytest

from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.contrib import Worker
from agentctl_core.kernel.points import Points
from agentctl_core.kernel.workers import Supervisor


def _until(condition, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


class _Waits:
    """Records the waits and returns at once, moving the clock on."""

    def __init__(self, clock: FakeClock, limit: int = 1000) -> None:
        self.clock, self.limit, self.seconds = clock, limit, []

    def __call__(self, stop: threading.Event, seconds: float) -> bool:
        self.seconds.append(seconds)
        self.clock.advance(seconds)
        if len(self.seconds) >= self.limit:
            stop.wait()
        return stop.is_set()


def _supervisor(*items: Worker, limit: int = 1000, **options):
    points = Points()
    points.define("core.workers", Worker, owner="core", key="id")
    for item in items:
        points.contribute("core.workers", item, owner="core")
    clock = FakeClock()
    waits = _Waits(clock, limit)
    changes = []
    supervisor = Supervisor(
        points,
        clock,
        logging.getLogger("actl.test"),
        wait=waits,
        on_change=lambda: changes.append(1),
        **options,
    )
    return supervisor, waits, changes


@pytest.fixture
def stopping():
    made = []
    yield made.append
    for supervisor in made:
        supervisor.stop()


def test_a_periodic_worker_runs_pass_after_pass(stopping) -> None:
    calls = []
    supervisor, waits, _ = _supervisor(
        Worker("tick", lambda stop: calls.append(1), every=5), limit=3
    )
    stopping(supervisor)
    supervisor.start()
    _until(lambda: len(waits.seconds) == 3)
    assert len(calls) == 3 and waits.seconds == [5, 5, 5]
    [status] = supervisor.status()
    assert status["id"] == "tick" and status["restarts"] == 0 and status["last_run"]


def test_a_failing_pass_does_not_end_a_periodic_worker(stopping) -> None:
    def fail(stop):
        raise RuntimeError("boom")

    supervisor, waits, changes = _supervisor(Worker("bad", fail, every=1), limit=3)
    stopping(supervisor)
    supervisor.start()
    _until(lambda: len(waits.seconds) == 3)
    assert supervisor.status()[0]["last_error"] == "boom" and changes


def test_a_loop_that_fails_is_restarted_later_each_time(stopping) -> None:
    def fail(stop):
        raise ValueError("no")

    supervisor, waits, _ = _supervisor(Worker("loop", fail), limit=7)
    stopping(supervisor)
    supervisor.start()
    _until(lambda: len(waits.seconds) == 7)
    assert waits.seconds == [1, 2, 5, 10, 30, 30, 30]
    assert supervisor.status()[0]["restarts"] == 7
    assert supervisor.status()[0]["state"] == "backoff"


def test_a_loop_that_ran_long_starts_the_backoff_afresh(stopping) -> None:
    holder = {}

    def fail(stop):
        if len(holder["waits"].seconds) == 2:
            holder["waits"].clock.advance(120)
        raise ValueError("no")

    supervisor, holder["waits"], _ = _supervisor(Worker("loop", fail), limit=4)
    stopping(supervisor)
    supervisor.start()
    _until(lambda: len(holder["waits"].seconds) == 4)
    assert holder["waits"].seconds == [1, 2, 1, 2]


def test_a_loop_runs_until_told_to_stop() -> None:
    running = threading.Event()

    def loop(stop):
        running.set()
        stop.wait()

    supervisor, _, _ = _supervisor(Worker("loop", loop))
    supervisor.start()
    assert running.wait(5)
    assert supervisor.status()[0]["state"] == "running"
    supervisor.stop()
    assert supervisor.status()[0]["state"] == "stopped"


def test_a_loop_that_returns_is_done(stopping) -> None:
    supervisor, waits, _ = _supervisor(Worker("once", lambda stop: None))
    stopping(supervisor)
    supervisor.start()
    _until(lambda: supervisor.status()[0]["state"] == "done")
    assert waits.seconds == []


@pytest.mark.parametrize("every", [1, None])
def test_a_watched_worker_waits_for_a_watcher(stopping, every) -> None:
    watching, calls = threading.Event(), []

    def work(stop):
        calls.append(1)

    supervisor, waits, _ = _supervisor(
        Worker("w", work, every=every, when="watched"), watched=watching.is_set, limit=10**9
    )
    stopping(supervisor)
    supervisor.start()
    _until(lambda: len(waits.seconds) > 3)
    assert calls == [] and supervisor.status()[0]["state"] == "waiting"
    watching.set()
    _until(lambda: calls)


def test_stop_does_not_wait_for_a_stuck_worker() -> None:
    release = threading.Event()
    points = Points()
    points.define("core.workers", Worker, owner="core", key="id")
    points.contribute("core.workers", Worker("stuck", lambda stop: release.wait()), owner="core")
    from agentctl_core.kernel.clock import SystemClock

    supervisor = Supervisor(points, SystemClock(), logging.getLogger("actl.test"))
    supervisor.start()
    started = time.monotonic()
    supervisor.stop(0.2)
    assert time.monotonic() - started < 2
    release.set()
