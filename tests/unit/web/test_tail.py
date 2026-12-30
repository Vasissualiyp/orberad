"""The journal tailer as the server's event source."""

import threading

from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.journal import Journal, Tailer
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.types import Event
from agentctl_core.testing.tmux import wait_for
from agentctl_core.web import tail


def setup(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path / "a")})
    paths.ensure()
    clock = FakeClock()
    bus = Bus()
    seen: list[Event] = []
    bus.subscribe("*", seen.append)
    return paths, clock, bus, seen, Journal(paths.journal_dir, clock=clock)


def test_lines_become_events_in_order_from_the_end_on(tmp_path):
    paths, clock, bus, seen, journal = setup(tmp_path)
    journal.append(Event("agent.added", {"n": 0}))
    tailer = Tailer(paths.journal_dir, start="end", clock=clock)
    journal.append(Event("agent.changed", {"n": 1}, scope="box1/x", origin="hook"))
    journal.append(Event("agent.sent", {"n": 2}))
    assert tail.pump(tailer, bus) == 2
    bus.drain()
    assert [(e.name, e.data["n"], e.scope) for e in seen] == [
        ("agent.changed", 1, "box1/x"),
        ("agent.sent", 2, None),
    ]
    bus.close()


def test_the_next_day_is_followed(tmp_path):
    paths, clock, bus, seen, journal = setup(tmp_path)
    tailer = Tailer(paths.journal_dir, start="end", clock=clock)
    journal.append(Event("agent.changed", {"n": 1}))
    clock.advance(86400)
    journal.append(Event("agent.changed", {"n": 2}, ts=iso(clock=clock)))
    tail.pump(tailer, bus)
    bus.drain()
    assert [e.data["n"] for e in seen] == [1, 2]
    bus.close()


def test_a_bad_name_does_not_stop_the_others(tmp_path):
    paths, clock, bus, seen, journal = setup(tmp_path)
    tailer = Tailer(paths.journal_dir, start="end", clock=clock)
    journal.append(Event("Not A Name"))
    journal.append(Event("agent.changed"))
    assert tail.pump(tailer, bus) == 2
    bus.drain()
    assert [e.name for e in seen] == ["agent.changed"]
    bus.close()


def test_the_worker_publishes_until_it_is_stopped(tmp_path):
    paths, clock, bus, seen, journal = setup(tmp_path)
    live = tail.Live(paths, bus, clock)
    stop = threading.Event()
    thread = threading.Thread(target=live.tail, args=(stop,))
    thread.start()
    try:

        def arrived():
            journal.append(Event("agent.changed"))
            bus.drain()
            return seen

        wait_for(arrived)
    finally:
        stop.set()
        thread.join(5)
    assert not thread.is_alive()
    live.reconcile(stop)  # without a hub there is nothing to do
    live.turns(stop)
    bus.close()
