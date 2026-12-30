"""The hub: numbers every frame, keeps the last ones for resuming, and feeds the open streams.

Two locks: `_work` serialises everything that reads the backend (so what is published matches
what a new stream is told), `_lock` guards the ring and the streams and is never held while
calling out.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable, Sequence
from typing import TYPE_CHECKING, Any

from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Event
from agentctl_core.web.http import HttpError
from agentctl_core.web.sse import frames
from agentctl_core.web.sse.frames import Devices
from agentctl_core.web.sse.stream import Stream

if TYPE_CHECKING:
    from agentctl_core.web.context import AppContext

RING = 500
PER_DEVICE = 8
TOTAL = 64
WATCH_MAX = 10
OPENING_TURNS = 20
COALESCE_S = 0.1
REMEMBER = 200  # watched agents and tabs kept for resuming


def _start(page: Any) -> dict[str, Any]:
    """Where the conversation goes on before the turns of this page."""
    return {"first": page.first, "truncated_before": page.truncated_before}


class Hub:
    def __init__(self, app: AppContext) -> None:
        self.app = app
        self.backend = app.backend
        self.epoch: str = self.backend.epoch
        self._lock = threading.RLock()
        self._work = threading.RLock()
        self._n = 0
        self._ring: deque[frames.Entry] = deque(maxlen=RING)
        self._roles: dict[str, str] = {}  # SSE frame name -> role of its core.sse_events item
        self._streams: list[Stream] = []
        self._tracks: OrderedDict[str, frames.Track] = OrderedDict()
        # (device, tab) -> (the watch list of the stream's address, what it watches now)
        self._tabs: OrderedDict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]]
        self._tabs = OrderedDict()
        self._view: frames.View | None = None
        self._failing = False
        self._dirty: set[str] = set()
        self._timer: threading.Timer | None = None
        self._closed = False
        self._revoked: set[str] = set()
        self._settings: set[tuple[str, int]] = set()
        self._log = logging.getLogger("actl.web")
        self._undo: list[Callable[[], None]] = []
        self._connect()
        self.flush()
        live = app.services.get("core.live")
        if live is not None:
            live.attach(self)

    # -- sources ---------------------------------------------------------------------------------

    def _connect(self) -> None:
        bus = self.app.bus
        self._undo.append(self.backend.subscribe(self._on_change))
        self._undo.append(bus.subscribe("device.revoked", self._on_revoked, name="sse-devices"))
        self._undo.append(bus.subscribe("settings.*", self._on_settings, name="sse-settings"))
        for name in ("workspace.changed", "notify.raised"):
            self._undo.append(bus.subscribe(name, self._on_addressed, name=f"sse-{name}"))
        for pattern in ("group.*", "host.*"):
            self._undo.append(bus.subscribe(pattern, self._on_change, name=f"sse-{pattern}"))
        for item in self.app.points.items("core.sse_events"):
            forward = self._forwarder(item)
            self._undo.append(bus.subscribe(item.name, forward, name=f"sse-{item.name}"))

    def _on_change(self, event: Event) -> None:
        if event.name.startswith("settings."):
            self._on_settings(event)
            return
        with self._lock:
            if event.scope:
                self._dirty.add(event.scope)
            if self._timer is None and not self._closed:
                self._timer = threading.Timer(COALESCE_S, self._coalesced)
                self._timer.daemon = True
                self._timer.start()

    def _coalesced(self) -> None:
        with self._lock:
            self._timer = None
            dirty, self._dirty = self._dirty, set()
        self.flush()
        with self._work:
            for ref in self._watched_refs() & dirty:
                self._poll(ref)

    def _on_revoked(self, event: Event) -> None:
        device = event.data.get("id")
        with self._lock:
            if not isinstance(device, str) or device in self._revoked:
                return  # the route and the journal both tell
            self._revoked.add(device)
        self.publish("device", {"id": device, "revoked": True})
        with self._lock:
            own = [s for s in self._streams if s.device == device and s.live]
        for stream in own:
            stream.finish()

    def _on_settings(self, event: Event) -> None:
        owner, rev = event.data.get("owner"), event.data.get("rev")
        with self._lock:
            if rev is not None and (owner, rev) in self._settings:
                return  # the route and the backend may both tell
            self._settings.add((owner, rev))
        self.publish("settings", {"owner": owner, "rev": rev})

    def _on_addressed(self, event: Event) -> None:
        if found := frames.addressed(event):
            self.publish(found[0], found[1], devices=found[2])

    def _forwarder(self, item: Any) -> Callable[[Event], None]:
        def forward(event: Event) -> None:
            data = item.project(event) if item.project else event.data
            if data is None or (item.scope == "watched" and not event.scope):
                return
            scope = event.scope if item.scope == "watched" else None
            self.publish(f"x.{item.name}", data, scope=scope)

        self._roles[f"x.{item.name}"] = item.role

        return forward

    # -- publishing ------------------------------------------------------------------------------

    def publish(self, event: str, data: Any, *, main: Any = None, scope: str | None = None,
                devices: Devices = None) -> None:  # fmt: skip
        """Number one frame, remember it and hand it to the streams (of `devices`) it is for."""
        role = self._roles.get(event, "viewer")  # owner: owner streams only, also on a resume
        with self._lock:
            self._n += 1
            ident = f"{self.epoch}.{self._n}"
            every = frames.frame(event, data, ident)
            short = every if main is None else frames.frame(event, main, ident)
            entry = frames.Entry(self._n, every, short, scope, role, devices)
            self._ring.append(entry)
            for stream in list(self._streams):
                if stream.live and (text := entry.text(stream)):
                    stream.push(text)

    def publish_threadsafe(self, event_name: str, data: Any, scope: str | None = None) -> None:
        self.publish(event_name, data, scope=scope)

    def flush(self) -> None:
        """Publish how the fleet differs from what was sent last."""
        with self._work:
            try:
                view = frames.View.of(self.backend.fleet(all=True))
            except Exception:
                self._log.exception("cannot read the fleet")
                if not self._failing:
                    self._failing = True
                    notice = {"level": "warn", "text": "The list of agents is not updating."}
                    self.publish("notice", notice)
                return
            if self._failing:
                self._failing = False
                self.publish("notice", {"level": "info", "text": "The list is updating again."})
            old, self._view = self._view, view
            if old is not None and (change := frames.delta(old, view)):
                self.publish("fleet", change[0], main=change[1])

    def reconcile(self) -> None:
        self.flush()

    # -- conversations ---------------------------------------------------------------------------

    def _page(self, ref: str, **where: Any) -> Any:
        """A transcript page, or None when there is nothing to show."""
        try:
            return self.backend.transcript(ref, **where)
        except (NotFound, NotImplementedError):
            return None
        except Refused as error:  # the fleet says that the machine is down
            if error.code != "host_down":
                self._log.exception("cannot read a transcript")
            return None
        except Exception:
            self._log.exception("cannot read a transcript")
            return None

    def _poll(self, ref: str) -> None:
        """Publish the new and changed turns of a tracked conversation. `_work` is held."""
        track = self._tracks.get(ref)
        for _ in range(5):  # a long catch-up continues at the next poll
            if track is None:
                return
            page = self._page(ref, since=track.cursor or None)
            if page is None:
                return
            changed = track.take(page, keep=RING)
            if changed or page.reset:
                out = {"agent": ref, "turns": changed, "cursor": page.cursor}
                if page.reset:
                    out |= {"reset": True, **_start(page)}
                self.publish("turns", out, scope=ref)
            if not page.more:
                return

    def _newest(self, ref: str, *, reset: bool = False) -> dict[str, Any]:
        """The newest turns of one agent, for one stream; starts tracking it. `_work` is held."""
        self._poll(ref)
        page = self._page(ref, limit=OPENING_TURNS)
        turns = [frames.turn_dict(t) for t in page.turns] if page else []
        cursor = page.cursor if page else ""
        if ref not in self._tracks:
            track = self._tracks[ref] = frames.Track()
            if page:
                track.take(page, keep=RING)
        self._tracks.move_to_end(ref)
        while len(self._tracks) > REMEMBER:
            self._tracks.popitem(last=False)
        out = {"agent": ref, "turns": turns, "cursor": cursor}
        if page:
            out |= _start(page)
        if reset:
            out["reset"] = True
        return out

    def _watched_refs(self) -> set[str]:
        with self._lock:
            return {ref for s in self._streams if s.live for ref in s.watched}

    def poll_turns(self) -> None:
        with self._work:
            for ref in self._watched_refs():
                self._poll(ref)

    def _full_refs(self, refs: Sequence[str]) -> tuple[str, ...]:
        """The refs as cards name them, however the client wrote them."""
        out = []
        for ref in refs:
            try:
                out.append(self.backend.agent(ref).card.ref)
            except Exception:
                out.append(ref)
        return tuple(dict.fromkeys(out))

    # -- streams ---------------------------------------------------------------------------------

    def reserve(self, device: str, *, tab: str = "", every: bool = False) -> Stream:
        """A place for one more stream of this device, or 429."""
        stream = Stream(
            asyncio.get_running_loop(), device=device, tab=tab, every=every, on_end=self.release
        )
        with self._lock:
            mine = sum(1 for s in self._streams if s.device == device)
            if mine >= PER_DEVICE or len(self._streams) >= TOTAL:
                raise HttpError(429, "streams", "too many open streams")
            self._streams.append(stream)
        return stream

    def release(self, stream: Stream) -> None:
        with self._lock:
            if stream in self._streams:
                self._streams.remove(stream)

    def body(self, stream: Stream, opening: list[str]) -> AsyncIterator[bytes]:
        every_s = self.app.config.get("web.sse_keepalive_s", 15)
        return stream.body(
            opening, every_s=every_s, valid=lambda: self.app.sessions.valid(stream.device)
        )

    def open(
        self,
        stream: Stream,
        watch: Sequence[str],
        *,
        role: str = "owner",
        last_id: str | None = None,
        have: str | None = None,
    ) -> list[str]:
        """The first frames of a stream, which is live from here on. Blocks; not for the loop."""
        stream.role = role
        with self._work:
            refs = self._full_refs(watch)
            key = (stream.device, stream.tab)
            asked, held = refs, ()
            if last_id is not None and key in self._tabs:
                was_asked, held = self._tabs[key]
                if was_asked == asked:
                    refs = held  # an automatic reconnect: the address has the old list
            self._remember(key, asked, refs)
            stream.watched = refs
            self.flush()
            reason = None
            if last_id is not None:
                for ref in refs:
                    self._poll(ref)
                after, reason = self._resumable(last_id)
                if reason is None:
                    fresh = [r for r in refs if r not in held or r not in self._tracks]
                    turns = [frames.frame("turns", self._newest(r, reset=True)) for r in fresh]
                    with self._lock:
                        replay = [t for e in self._ring if e.n > after and (t := e.text(stream))]
                        self._go_live(stream)
                    return replay + turns
            turns = [self._newest(ref) for ref in refs]
            out = [frames.frame("reset", {"reason": reason})] if reason else []
            with self._lock:
                ident = f"{self.epoch}.{self._n}"
                hello = frames.hello(self.app, stream.device, role, self.backend.now())
                out.append(frames.frame("hello", hello))
                view = self._view or frames.View({}, dict.fromkeys(frames.EXTRAS, ()), 0)
                same = have == f"{self.epoch}.{view.rev}"
                rest = [("fleet", view.snapshot(stream.every, same=same))]
                rest += [("turns", t) for t in turns]
                # Only the last frame has the id: a client cut off before it starts over.
                out += [frames.frame(name, data) for name, data in rest[:-1]]
                out.append(frames.frame(*rest[-1], ident))
                self._go_live(stream)
            return out

    def _go_live(self, stream: Stream) -> None:
        stream.live = True
        if stream.device in self._revoked:  # while the opening was built
            stream.push(frames.frame("device", {"id": stream.device, "revoked": True}))
            stream.finish()
        elif self._closed:
            stream.finish()

    def _resumable(self, last_id: str) -> tuple[int, str | None]:
        """(the number to resume after, None) or (0, why a reset is needed)."""
        epoch, _, number = last_id.partition(".")
        if epoch != self.epoch or not (number.isascii() and number.isdigit()):
            return 0, "epoch"
        after = int(number)
        with self._lock:
            oldest = self._ring[0].n if self._ring else self._n + 1
            if not oldest - 1 <= after <= self._n:
                return 0, "ring"
        return after, None

    def _remember(self, key: tuple[str, str], asked: tuple[str, ...], now: tuple[str, ...]) -> None:
        self._tabs[key] = (asked, now)
        self._tabs.move_to_end(key)
        while len(self._tabs) > REMEMBER:
            self._tabs.popitem(last=False)

    def watch(self, device: str, refs: Sequence[str], tab: str | None = None) -> None:
        """Replace what the device's streams watch (only the tab's, when given)."""
        with self._work:
            wanted = self._full_refs(refs)
            with self._lock:
                mine = [s for s in self._streams if s.device == device and s.live]
                mine = [s for s in mine if tab is None or s.tab == tab]
            for stream in mine:
                added = [r for r in wanted if r not in stream.watched]
                turns = [frames.frame("turns", self._newest(r)) for r in added]
                with self._lock:
                    stream.watched = wanted
                    for text in turns:
                        stream.push(text)
                key = (device, stream.tab)
                self._remember(key, self._tabs.get(key, (wanted, wanted))[0], wanted)

    def watched(self) -> bool:
        with self._lock:
            return bool(self._streams)

    def drop_all(self) -> int:
        """End every stream without a frame; returns how many."""
        with self._lock:
            ending, self._streams = self._streams, []
        for stream in ending:
            stream.finish()
        return len(ending)

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
        for undo in self._undo:
            undo()
        self._undo = []
        self.drop_all()
