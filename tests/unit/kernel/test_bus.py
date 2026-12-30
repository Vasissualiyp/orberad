import threading
import time

import pytest

from agentctl_core.kernel.bus import Bus
from agentctl_core.model.types import Event


@pytest.fixture
def bus():
    bus = Bus()
    yield bus
    bus.close()


def test_patterns_and_order(bus):
    got = {"exact": [], "prefix": [], "star": []}
    bus.subscribe("agent.added", lambda e: got["exact"].append(e.name))
    bus.subscribe("agent.*", lambda e: got["prefix"].append(e.name))
    bus.subscribe("*", lambda e: got["star"].append(e.name))
    sent = ["agent.added", "agent.changed", "agents.x", "group.added"]
    for name in sent:
        bus.publish(Event(name=name))
    assert bus.drain()
    assert got == {"exact": ["agent.added"], "prefix": sent[:2], "star": sent}


def test_bad_names_and_empty_ts(bus):
    got = []
    bus.subscribe("*", got.append)
    for bad in ["", "agent", "Agent.added", "agent.", "agent.a b"]:
        with pytest.raises(ValueError):
            bus.publish(Event(name=bad))
    bus.publish(Event(name="a.b"))
    assert bus.drain() and got[0].ts


def test_a_raising_handler_does_not_stop_others(bus):
    got = []

    def raising(event):
        raise SystemExit(1)

    bus.subscribe("*", raising, name="bad")
    bus.subscribe("*", got.append, name="good")
    bus.publish(Event(name="a.b"))
    bus.publish(Event(name="a.c"))
    assert bus.drain() and len(got) == 2
    assert bus.stats["bad"]["errors"] == 2 and bus.stats["good"]["delivered"] == 2


def test_a_slow_handler_delays_nobody(bus):
    release, got = threading.Event(), threading.Event()
    bus.subscribe("*", lambda e: release.wait(10))
    bus.subscribe("*", lambda e: got.set())
    started = time.monotonic()
    bus.publish(Event(name="a.b"))
    assert time.monotonic() - started < 0.05
    assert got.wait(5)
    assert not bus.drain(0.05)
    release.set()
    assert bus.drain()


def test_slow_handlers_are_counted():
    bus = Bus(slow_s=0.0)
    bus.subscribe("*", lambda e: None, name="s")
    bus.publish(Event(name="a.b"))
    assert bus.drain() and bus.stats["s"]["slow"] == 1
    bus.close()


def test_overflow_drops_the_oldest():
    bus = Bus(queue_size=2)
    entered, release, got = threading.Event(), threading.Event(), []

    def handler(event):
        entered.set()
        release.wait(10)
        got.append(event.name)

    bus.subscribe("*", handler, name="h")
    bus.publish(Event(name="a.n0"))
    assert entered.wait(5)
    for n in range(1, 5):
        bus.publish(Event(name=f"a.n{n}"))
    release.set()
    assert bus.drain()
    assert got == ["a.n0", "a.n3", "a.n4"] and bus.stats["h"]["dropped"] == 2
    bus.close()


def test_unsubscribe_and_close(bus):
    got = []
    stop = bus.subscribe("*", got.append)
    bus.subscribe("*", got.append)
    assert set(bus.stats) == {"*", "*#2"}
    stop()
    stop()
    bus.publish(Event(name="a.b"))
    assert bus.drain() and len(got) == 1
    bus.close()
    bus.publish(Event(name="a.b"))
    bus.subscribe("*", got.append)()
    assert dict(bus.stats) == {} and len(got) == 1


def test_a_handler_may_unsubscribe_itself(bus):
    got = []
    stop = bus.subscribe("*", lambda e: (got.append(e), stop()))
    bus.publish(Event(name="a.b"))
    bus.publish(Event(name="a.b"))
    assert bus.drain()
    assert len(got) == 1
