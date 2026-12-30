"""Delivery of notifications in the web server.

Fleet changes and a few bus events become notes; each note goes to the devices whose settings
want it, through the channels of `core.notify_channels`.
"""

from __future__ import annotations

import functools
import logging
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Any

from agentctl_core.auth import CHANNEL
from agentctl_core.auth.channels import answers_allowed
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.kernel import log
from agentctl_core.kernel.contrib import NotifyChannel, NotifyKind, RateCategory, Worker
from agentctl_core.model.types import Event

RATES = {"push": 12, "pushtest": 3, "presence": 30}
SNAPSHOT_DELAY_S = 0.25
PRESENT_S = 90.0
SEND_WAIT_S = 12.0  # a push is given up after 10 s; a slower channel finishes on its own
REFUSED_GAP_S = 300
BUS_EVENTS = ("device.added", "device.revoked", "device.refused", "notify.request")
# why a linked chat ended, in words
ENDED = {
    "manual": "signed out by you",
    "mass": "every device was signed out",
    "logout": "signed out",
    "idle": "unused for too long",
    "expired": "it reached its age limit",
    "replaced": "linked again",
    "unlinked": "unlinked from the chat",
}

Note = dict[str, Any]


def _public(note: Note, settings: dict[str, Any]) -> Note:
    """The note as it leaves the runner: agent text only for a device that asked for it."""
    hidden = {"exclude"} if settings.get("show_text") else {"exclude", "detail"}
    return {k: v for k, v in note.items() if k not in hidden}


class NotifyWeb:
    """The contributor, and the service `core.notify`."""

    id = "core.notify-web"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        self._api = api
        self._booted: Any = None
        self._runner: Runner | None = None
        self._lock = threading.Lock()
        api.points.contribute("core.workers", Worker("notify", self._run))
        for name, per_minute in RATES.items():
            api.points.contribute("core.rate_limits", RateCategory(name, per_minute))
        page = NotifyChannel("page", self._page, per_device=True)
        api.points.contribute("core.notify_channels", page)
        api.services.provide("core.notify", self, version="1.0")
        api.on_ready(self._ready)

    def _ready(self, booted: Any) -> None:
        self._booted = booted

    @property
    def runner(self) -> Runner:
        """Made on first use: a process that never notifies opens no stores."""
        with self._lock:
            if self._runner is None:
                from agentctl_core.notify.store import PushStore

                booted, journal = self._booted, self._api.journal()
                sessions = SessionStore(
                    booted.paths, config=booted.config, clock=booted.clock, journal=journal
                )
                self._runner = Runner(
                    backend=booted.services.require("core.backend", ">=1,<2"),
                    bus=booted.bus,
                    journal=journal,
                    sessions=sessions,
                    store=PushStore(booted.paths),
                    channels=booted.points.items("core.notify_channels"),
                    kinds=booted.points.items("core.notify_kinds"),
                    clock=booted.clock,
                    chat=self._chat,
                )
            return self._runner

    def _chat(self, channel: str) -> tuple[str, bool]:
        """(title, whether its chats may answer) of a person channel."""
        from agentctl_core.web.persons import title_of

        title = title_of(self._booted, channel) or channel
        return title, answers_allowed(self._booted.config, channel)

    def listen(self) -> None:
        """Subscribe now, before any worker has started (a server's start)."""
        self.runner.listen()

    def _run(self, stop: threading.Event) -> None:
        self.runner.run(stop)

    def _page(self, note: Note, target: dict[str, Any]) -> None:
        self.runner.page_send(note, target)

    def note(
        self, kind: str, title: str, text: str = "", ref: str | None = None, url: str | None = None
    ) -> str | None:
        data = {"kind": kind, "title": title, "text": text, "ref": ref, "url": url}
        return self.runner.request({k: v for k, v in data.items() if v is not None})


class Runner:
    def __init__(
        self,
        *,
        backend: Any,
        bus: Any,
        journal: Any,
        sessions: SessionStore,
        store: Any,
        channels: Sequence[NotifyChannel],
        kinds: Sequence[NotifyKind],
        clock: Any,
        pool_size: int = 4,
        chat: Callable[[str], tuple[str, bool]] = lambda channel: (channel, False),
    ) -> None:
        from agentctl_core.notify.policy import Gate

        self.backend, self.bus, self.journal = backend, bus, journal
        self.sessions, self.store, self.clock = sessions, store, clock
        self.channels = tuple(channels)
        self._chat = chat
        self._defaults = {kind.id: kind.default for kind in kinds}
        self._gate = Gate()
        self._lock = threading.Lock()  # the gate, between the threads that deliver
        self._pool = ThreadPoolExecutor(pool_size, thread_name_prefix="notify")
        self._present: dict[str, float] = {}  # device -> monotonic time it stops counting
        self._previous: dict[str, Any] | None = None
        self._changed = threading.Event()
        self._undo: list[Any] = []
        self._complained: dict[str, int] = {}  # channel -> the minute it was last logged
        self._log: logging.Logger = log.get("notify")

    # -- sources ---------------------------------------------------------------------------------

    def listen(self) -> None:
        if self._undo:
            return
        self._undo = [self.backend.subscribe(self.on_event)]
        self._undo += [
            self.bus.subscribe(name, self.on_event, name="notify") for name in BUS_EVENTS
        ]

    def run(self, stop: threading.Event) -> None:
        self.listen()
        try:
            self.snapshot()  # the baseline
            while not stop.is_set():
                if not self._changed.wait(SNAPSHOT_DELAY_S):
                    continue
                if stop.wait(SNAPSHOT_DELAY_S):  # let changes that belong together arrive
                    break
                self._changed.clear()
                for note in self.snapshot():
                    self.deliver(note)
        finally:
            undo, self._undo = self._undo, []
            for unsubscribe in undo:
                unsubscribe()

    def on_event(self, event: Event) -> None:
        from agentctl_core.notify import transitions

        if event.name.startswith("agent."):
            self._changed.set()
        elif note := self._chat_note(event):
            self.deliver(note)
        elif event.name == "device.added":
            self.deliver(transitions.device_note(event.data, self.backend.now()))
        elif event.name == "device.revoked":
            self.store.forget(str(event.data.get("id", "")))
        elif event.name == "notify.request":
            self.request(event.data)

    def _chat_note(self, event: Event) -> Note | None:
        """The note about a linked chat; None for every other event. Only the journal's
        `device.revoked` names the method, so an end is told once."""
        from agentctl_core.notify import transitions

        data = event.data
        if event.name == "device.refused":
            about, now = str(data.get("channel", "")), self.backend.now()
            note = transitions.chat_note("Wrong code in a chat", self._chat(about)[0], about, now)
            # one in five minutes for a device: guessing must not use up its share of notes
            return note | {"since": f"{about} {now // REFUSED_GAP_S}"}
        method = str(data.get("method", ""))
        if event.name not in ("device.added", "device.revoked") or not method.startswith(CHANNEL):
            return None
        name, about = str(data.get("name", "")), str(data.get("id", ""))
        if event.name == "device.added":
            allowed = self._chat(method.removeprefix(CHANNEL))[1] and data.get("answers") is True
            title, said = "Chat linked", "can" if allowed else "cannot"
            text = f"{name}: {said} answer prompts"
        else:
            reason = str(data.get("reason", ""))
            title, text = "Chat unlinked", f"{name} ({ENDED.get(reason, reason)})"
        return transitions.chat_note(title, text, about, self.backend.now())

    def snapshot(self) -> list[Note]:
        from agentctl_core.notify import transitions

        cards = self.backend.fleet().cards
        notes = transitions.notes_from(self._previous, cards, self.backend.now())
        self._previous = {card.ref: card for card in cards}
        return notes

    def request(self, data: Any) -> str | None:
        from agentctl_core.notify import transitions

        note = transitions.request_note(data, self.backend.now())
        return note["id"] if self.deliver(note) else None

    # -- delivery --------------------------------------------------------------------------------

    def deliver(self, note: Note) -> dict[str, list[str]]:
        """Send one note; returns {channel id: the device ids, or "*", it went to}."""
        live = {  # a linked chat is no browser: nothing is delivered to it
            d.id: d for d in self.sessions.devices() if not d.method.startswith(CHANNEL)
        }
        self.store.prune(set(live))
        kind, now = note["kind"], self.clock.now()
        default = self._defaults.get(kind, True)
        targets = [
            d
            for d in live.values()
            if d.id != note.get("exclude") and (kind != "device" or d.role == "owner")
        ]
        jobs: list[tuple[NotifyChannel, str, Note, dict[str, Any]]] = []
        off = 0
        with self._lock:
            for device in targets:
                settings = self.store.settings(device.id)
                reason = self._gate.check(note, device.id, settings, now=now, default_on=default)
                if reason:
                    off += reason == "kind_off"
                    continue
                target = {"device": device.id, "role": device.role, "settings": settings}
                mine = [
                    (c, device.id, _public(note, settings), target)
                    for c in self.channels
                    if c.per_device and self._wants(c.id, device.id, settings)
                ]
                if mine:
                    self._gate.sent(note, device.id, now=now)
                    jobs += mine
        refused = off == len(targets) if targets else not default
        if not refused:
            jobs += [
                (c, "*", _public(note, {}), {"device": None})
                for c in self.channels
                if not c.per_device
            ]
        return self._send(jobs)

    def _wants(self, channel: str, device: str, settings: dict[str, Any]) -> bool:
        chosen = settings.get("channels", {}).get(channel) is not False
        if channel != "webpush" or not chosen:
            return chosen
        # a device that is looking gets the page channel alone
        present = self._present.get(device, 0.0) > self.clock.monotonic()
        return not present and self.store.subscription(device) is not None

    def _send(self, jobs: list) -> dict[str, list[str]]:
        futures: dict[Future, tuple[str, str]] = {}
        for channel, who, note, target in jobs:
            future = self._pool.submit(channel.send, note, target)
            future.add_done_callback(functools.partial(self._failed, channel.id))
            futures[future] = (channel.id, who)
        wait(futures, SEND_WAIT_S)
        sent: dict[str, list[str]] = {}
        for future, (channel_id, who) in futures.items():
            if not (future.done() and future.exception()):
                sent.setdefault(channel_id, []).append(who)
        return sent

    def _failed(self, channel: str, future: Future) -> None:
        error = future.exception()
        minute = int(self.clock.monotonic() // 60)
        if error is not None and self._complained.get(channel) != minute:
            self._complained[channel] = minute
            self._log.warning("notification channel %s failed", channel, exc_info=error)

    def page_send(self, note: Note, target: dict[str, Any]) -> None:
        public = _public(note, target.get("settings") or {})
        data = {"note": public, "to": [target["device"]]}
        self.bus.publish(Event("notify.raised", data, origin="web"))

    def present(self, device: str, visible: bool) -> None:
        if visible:
            self._present[device] = self.clock.monotonic() + PRESENT_S
        else:
            self._present.pop(device, None)

    def test(self, device: str) -> dict[str, Any]:
        """A test note to one device, past its settings and its presence."""
        from agentctl_core.notify import kinds, transitions, webpush

        data = {"kind": "test", "title": "Test notification", "text": "Notifications work."}
        note = transitions.request_note(data, self.backend.now())
        self.page_send(note, {"device": device, "settings": self.store.settings(device)})
        if self.store.subscription(device) is None or not webpush.available():
            return {"status": None, "ok": False, "dropped": False}
        ttl, urgency = kinds.delivery("test")
        status = webpush.push(
            self.store,
            device,
            _public(note, {}),
            ttl=ttl,
            urgency=urgency,
            topic=note.get("tag", "test"),
        )
        return {
            "status": status,
            "ok": status is not None and 200 <= status < 300,
            "dropped": self.store.subscription(device) is None,
        }
