"""The delivery of notes: who gets what, through which channel."""

import importlib
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.types import Identity
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.contrib import NotifyChannel
from agentctl_core.kernel.journal import Journal, Tailer
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Card, Event, Permission
from agentctl_core.notify.kinds import KINDS
from agentctl_core.notify.store import PushStore
from agentctl_core.web import notes, tail

SUBSCRIPTION = {"endpoint": "https://push.example.com/x", "keys": {"p256dh": "k", "auth": "a"}}


class Backend:
    def __init__(self, clock):
        self.clock, self.cards, self.listeners = clock, [], []

    def fleet(self):
        return SimpleNamespace(cards=tuple(self.cards))

    def now(self):
        return self.clock.now()

    def subscribe(self, fn):
        self.listeners.append(fn)
        return lambda: self.listeners.remove(fn)

    def show(self, word, key="a1", **more):
        since = more.pop("since", None) or time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now())
        )
        card = Card(
            f"box1/{key}", "box1", key, key, "fake", "x", word, since, cwd="/srv/web/api", **more
        )
        self.cards = [c for c in self.cards if c.key != key] + [card]


class World:
    def __init__(self, extra=()):
        paths = Paths.from_env()
        paths.ensure()
        self.clock = FakeClock(1_900_000_000.0)
        self.backend = Backend(self.clock)
        self.bus = Bus()
        self.journal = Journal(paths.journal_dir, clock=self.clock)
        self.paths = paths
        self.sessions = SessionStore(paths, clock=self.clock)
        self.store = PushStore(paths)
        self.pushed, self.paged = [], []
        self.bus.subscribe("notify.raised", self.paged.append)
        channels = [
            NotifyChannel("webpush", lambda n, t: self.pushed.append((t["device"], n)), True),
            *extra,
            # the runner does not exist yet
            NotifyChannel("page", lambda n, t: self.runner.page_send(n, t), True),  # noqa: PLW0108
        ]
        self.runner = notes.Runner(
            backend=self.backend,
            bus=self.bus,
            journal=self.journal,
            sessions=self.sessions,
            store=self.store,
            channels=channels,
            kinds=KINDS,
            clock=self.clock,
        )

    def device(self, role="owner", subscribed=True):
        identity = Identity("pair", "pair:test")
        device = self.sessions.issue(identity, name=role, role=role, method="pair")[1].id
        if subscribed:
            sub = {**SUBSCRIPTION, "endpoint": f"https://push.example.com/{device}"}
            self.store.subscribe(device, sub, "test")
        return device

    def change(self, word, **more):
        """The notes of one change of the fleet, delivered."""
        self.runner.snapshot()
        self.clock.advance(30)
        self.backend.show(word, **more)
        return [self.runner.deliver(note) for note in self.runner.snapshot()]

    def pages(self):
        assert self.bus.drain()
        return [(e.data["to"][0], e.data["note"]) for e in self.paged]


@pytest.fixture
def world():
    made = World()
    yield made
    made.bus.close()


def test_a_transition_reaches_page_and_push_of_every_role(world):
    owner, viewer = world.device(), world.device("viewer")
    [sent] = world.change("waiting_input")
    assert sorted(sent["webpush"]) == sorted(sent["page"]) == sorted([owner, viewer])
    assert {to for to, _ in world.pages()} == {owner, viewer}
    assert world.pages()[0][1]["kind"] == "question"
    assert world.runner.snapshot() == []  # the same state is not sent again


def test_agent_text_reaches_only_a_device_that_asked(world):
    quiet, asking = world.device(), world.device()
    world.store.save_settings(asking, {"show_text": True})
    world.change("needs_permission", permission=Permission("npm test"))
    details = {device: note.get("detail") for device, note in world.pushed}
    assert details == {quiet: None, asking: "npm test"}
    assert {d: n.get("detail") for d, n in world.pages()} == details


def test_a_device_note_skips_viewers_and_the_new_device(world):
    owner, _viewer, new = world.device(), world.device("viewer"), world.device()
    world.runner.on_event(Event("device.added", {"id": new, "name": "phone", "role": "owner"}))
    assert [device for device, _ in world.pushed] == [owner]
    assert [to for to, note in world.pages()] == [owner]
    assert "exclude" not in world.pages()[0][1]


def test_a_present_device_gets_the_page_and_no_push_until_it_leaves(world):
    device = world.device()
    world.runner.present(device, True)
    [sent] = world.change("done")
    assert sent == {"page": [device]}
    world.runner.present(device, False)
    assert "webpush" in world.change("error")[0]
    world.runner.present(device, True)
    world.clock.advance(notes.PRESENT_S + 1)
    assert "webpush" in world.change("waiting_input")[0]


def test_channels_of_a_device_can_be_switched_off(world):
    device, unsubscribed = world.device(), world.device(subscribed=False)
    world.store.save_settings(device, {"channels": {"page": False}})
    [sent] = world.change("done")
    assert sent == {"webpush": [device], "page": [unsubscribed]}


@pytest.mark.parametrize(
    "patch",
    [
        {"kinds": {"done": False}},
        {"muted_until": "2090-01-01T00:00:00Z"},
        {"quiet": {"from": "00:00", "to": "23:59", "tz": "+00:00"}},
    ],
)
def test_kind_off_mute_and_quiet_are_per_device(world, patch):
    silent, other = world.device(), world.device()
    world.store.save_settings(silent, patch)
    [sent] = world.change("done")
    assert sent["webpush"] == sent["page"] == [other]


@pytest.fixture
def sample_c(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    module = importlib.import_module("sample_ext.c")
    module.SENT.clear()
    return module


def test_plugin_channels(world, sample_c):
    mine = []
    per = NotifyChannel("sample.per", lambda n, t: mine.append(t), True)
    other = World([per, NotifyChannel("sample-c.log", sample_c.send)])
    first, second = other.device(), other.device()
    other.store.save_settings(second, {"channels": {"sample.per": False}})
    [sent] = other.change("done")
    assert [t["device"] for t in mine] == [first]
    assert mine[0]["role"] == "owner" and "settings" in mine[0]
    assert sent["sample-c.log"] == ["*"]
    assert sample_c.SENT == [("done", "a1 finished", {"device": None})]
    # mute does not reach a channel of its own settings, a kind nobody wants does
    for device in (first, second):
        other.store.save_settings(device, {"muted_until": "2090-01-01T00:00:00Z"})
    assert other.change("error")[0] == {"sample-c.log": ["*"]}
    for device in (first, second):
        other.store.save_settings(device, {"kinds": {"waiting": False, "question": False}})
    assert other.change("waiting_input") == [{}]
    other.bus.close()


def test_a_kind_off_by_default_reaches_nobody(world, sample_c):
    other = World([NotifyChannel("sample-c.log", sample_c.send)])
    assert other.change("limited") == [{}]
    other.bus.close()


def test_a_failing_channel_does_not_stop_the_others():
    def broken(note, target):
        raise RuntimeError("no")

    world = World([NotifyChannel("sample.broken", broken, True)])
    device = world.device()
    [sent] = world.change("done")
    assert sent == {"webpush": [device], "page": [device]}
    world.bus.close()


def test_revoked_and_unknown_devices_are_forgotten(world):
    device = world.device()
    world.runner.on_event(Event("device.revoked", {"id": device}))
    assert world.store.subscription(device) is None
    world.store.subscribe("deadbeef", SUBSCRIPTION, "old")
    world.change("done")
    assert world.store.devices() == []


def test_the_loop_takes_changes_requests_and_stops(world):
    device = world.device()
    world.backend.show("done", key="old")  # there before the start: the baseline
    stop = threading.Event()
    thread = threading.Thread(target=world.runner.run, args=(stop,), daemon=True)
    thread.start()
    try:
        _until(lambda: world.backend.listeners and world.runner._previous is not None)
        world.clock.advance(30)
        world.backend.show("waiting_input")
        for listener in world.backend.listeners:
            listener(Event("agent.changed", {}, "box1/a1"))
        _until(lambda: world.pushed)
        tailer = Tailer(world.paths.journal_dir, start="end", clock=world.clock)
        world.journal.append(Event("notify.request", {"kind": "sample-c.ping", "title": "Ping"}))
        tail.pump(tailer, world.bus)
        _until(lambda: len(world.pushed) == 2)
        assert [n["kind"] for _, n in world.pushed] == ["question", "sample-c.ping"]
        assert {d for d, _ in world.pushed} == {device}
    finally:
        stop.set()
        thread.join(5)
    assert not thread.is_alive() and world.backend.listeners == []


def _until(done, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not done():
        assert time.monotonic() < deadline
        threading.Event().wait(0.01)
