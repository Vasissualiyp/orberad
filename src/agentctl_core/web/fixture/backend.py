"""The fixture backend: a generated fleet held in memory, moved by a clock."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import random
import threading
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import Clock, FakeClock, iso
from agentctl_core.kernel.contrib import CardField, SettingsSchema
from agentctl_core.kernel.errors import Ambiguous, NotFound, Refused
from agentctl_core.model import ids, state
from agentctl_core.model.types import Agent, Event, TimelineEvent, Turn
from agentctl_core.web.cardfields import CardFields
from agentctl_core.web.fixture import crowd, data, scenario, transcripts
from agentctl_core.web.fixture.actions import Actions
from agentctl_core.web.fixture.groups import GroupOps
from agentctl_core.web.fixture.lifecycle import Lifecycle
from agentctl_core.web.fixture.past import Past
from agentctl_core.web.fixture.projects import ProjectOps
from agentctl_core.web.fixture.views import Views, bad
from agentctl_core.web.fixture.writes import Writes
from agentctl_core.web.hostfields import HostFields

FIXED_START = 1_900_000_000.0
FAULTS = {"500", "timeout", "stale"}
MAX_CALLS = 10_000
_LOG = logging.getLogger(__name__)


def plugin_field() -> CardField:
    """The card field of the sample plugin."""
    return CardField(
        "fixture",
        lambda rec: {"tests": 12, "failing": 0} if rec.key == data.KEYS["plugin"] else None,
    )


SETTINGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Sample plugin",
    "properties": {
        "greeting": {"type": "string", "default": "hello"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 5},
        "verbose": {"type": "boolean", "default": False},
        "mode": {"type": "string", "enum": ["quiet", "loud"], "default": "quiet"},
    },
}
# the settings of the made-up plugin `forecast` of the Plugins page; not `sample`, which a
# plugin tested on the fixture server may be called (two schemas of one owner refuse to boot)
FORECAST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Forecast",
    "properties": {"place": {"type": "string", "default": "Home", "title": "Place"}},
}
CORE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Sessions",
    "properties": {
        "web.session.idle_days": {"type": "number", "minimum": 0, "default": 7},
        "web.session.absolute_days": {"type": "number", "minimum": 0, "default": 90},
    },
}


def default_schemas() -> tuple[SettingsSchema, ...]:
    return (
        SettingsSchema("core", "server", CORE_SCHEMA),
        SettingsSchema("fixture", "server", SETTINGS_SCHEMA),
        SettingsSchema("forecast", "server", FORECAST_SCHEMA),  # a plugin of the Plugins page
    )


class FixtureBackend(
    Actions, Lifecycle, Past, GroupOps, ProjectOps, Writes, Views, scenario.Timing
):
    """`clock` needs `advance`; a FakeClock moves only through `step`."""

    def __init__(
        self,
        seed: int = 0,
        clock: Clock | None = None,
        *,
        epoch: str | None = None,
        crowd: int = 0,
        hostile: bool = True,
    ):
        self.crowd, self.hostile = crowd, hostile
        self.clock = clock if clock is not None else FakeClock(FIXED_START)
        self.epoch = (
            epoch or hashlib.sha1(f"fixture {seed}".encode(), usedforsecurity=False).hexdigest()[:6]
        )
        self.lock = threading.RLock()
        self._dispatch = threading.RLock()
        self._dispatching = False
        self._waiting: deque[Event] = deque()
        self._subscribers: list[Callable[[Event], None]] = []
        self.card_fields = CardFields([plugin_field()])
        self.host_fields = HostFields()
        self.schemas: tuple[SettingsSchema, ...] = default_schemas()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.rev = 0
        self._resets = 0
        self._ticker: threading.Event | None = None
        self._load(seed)

    def _load(self, seed: int) -> None:
        self.seed = seed
        now = self.clock.now()
        self.world = data.build(seed, now, self.hostile)
        if seed != data.EMPTY_SEED:
            crowd.add(self.world, seed, now, self.crowd)
        self.rows = {
            key: transcripts.build(rec, self._rng(f"{seed} {key}"), now, self.hostile)
            for key, rec in self.world.records.items()
        }
        self.schedule = (
            scenario.Schedule()
            if seed == data.EMPTY_SEED
            else scenario.plan(self, self._rng(f"{seed} story"), now)
        )
        self.host_up = {name: up for name, (_, up, _, _) in data.HOSTS.items()}
        self.host_since = dict.fromkeys(data.HOSTS, now)
        self.touched: set[str] = set()
        self.held_hosts: set[str] = set()  # set by hand: the story leaves them alone
        self.faults: dict[str, list] = {}
        self.removed_groups: set[str] = set()
        self.removed_projects: set[str] = set()
        self.merged_into: dict[str, str] = {}  # a removed id -> the one that took its place
        self.groups_rev = self.projects_rev = self.layout_rev = self.settings_rev = 1
        self._runs: dict[str, int] = {}
        self._number = 20
        self._mod = 0
        self._last_history = 0.0
        self.calls.clear()
        self.rev += 1

    @staticmethod
    def _rng(name: str) -> random.Random:
        return random.Random(name)  # noqa: S311 - made-up data

    def reset(self, seed: int | None = None) -> None:
        """Start the world over, with the current seed unless one is given."""
        with self.lock:
            gone = list(self.world.records.values())
            self._resets += 1
            self.card_fields.clear()  # the new records start at the old revisions
            self._load(self.seed if seed is None else seed)
            for rec in gone:
                self.emit("agent.removed", {"key": rec.key}, rec)
            for rec in self.world.records.values():
                self.emit("agent.added", added(rec), rec)
            self.emit("group.changed", {"rev": self.groups_rev})
        self.flush()

    def cards_changed(self, refs: frozenset[str] | None) -> None:
        """A card field's `refresh` event came: as the real backend says it."""
        with self.lock:
            self.bump()
            self.emit("agent.cards", {"refs": None if refs is None else sorted(refs)})
        self.flush()

    # -- events, faults

    def subscribe(self, fn: Callable[[Event], None]) -> Callable[[], None]:
        with self.lock:
            self._subscribers.append(fn)

        def unsubscribe() -> None:
            with self.lock:
                if fn in self._subscribers:
                    self._subscribers.remove(fn)

        return unsubscribe

    def emit(self, name: str, fields: Mapping[str, Any], rec: Agent | None = None) -> None:
        scope = None if rec is None else data.ref_of(rec)
        self._waiting.append(Event(name, dict(fields), scope, self.stamp(), "fixture"))

    def flush(self) -> None:
        """Deliver waiting events. Never called with the state lock held."""
        with self._dispatch:
            if self._dispatching:  # a subscriber called back: the outer loop delivers
                return
            self._dispatching = True
            try:
                while self._waiting:
                    event = self._waiting.popleft()
                    for fn in list(self._subscribers):
                        try:
                            fn(event)
                        except Exception:
                            _LOG.exception("a subscriber failed on %s", event.name)
            finally:
                self._dispatching = False

    def hold_host(self, name: str, up: bool) -> None:
        """Take a machine down or bring it back; the story no longer changes it."""
        with self.lock:
            if name not in data.HOSTS:
                raise NotFound(f"no host {name!r}")
            if name == data.LOCAL:
                raise bad("this machine cannot go away")
            self.held_hosts.add(name)
            if self.host_up[name] != up:
                self.set_host(name, up)
        self.flush()

    def arm(self, method: str, error: str, count: int = 1) -> None:
        """Make the next `count` calls of a Backend method fail."""
        public = not method.startswith("_") and method not in ("subscribe", "now")
        if not public or not hasattr(getattr(type(self), method, None), "__wrapped__"):
            raise bad(f"no Backend method {method!r}")
        if error not in FAULTS:
            raise bad(f"error must be one of {', '.join(sorted(FAULTS))}")
        if not isinstance(count, int) or count < 1:
            raise bad("count must be 1 or more")
        with self.lock:
            self.faults[method] = [error, count]

    def enter(self, method: str, given: dict[str, Any]) -> None:
        self.calls.append((method, given))
        del self.calls[:-MAX_CALLS]
        fault = self.faults.get(method)
        if fault is None:
            return
        error = fault[0]
        fault[1] -= 1
        if fault[1] <= 0:
            del self.faults[method]
        if error == "500":
            raise RuntimeError(f"fault switch: {method}")
        if error == "timeout":
            raise TimeoutError(f"fault switch: {method}")
        extra = {}
        if isinstance(given.get("ref"), str):
            with contextlib.suppress(NotFound):
                extra = self.stale_extra(self.find(given["ref"]))
        raise Refused("stale", "the agent has moved on since you looked", **extra)

    @staticmethod
    def stale_extra(rec: Agent) -> dict[str, str]:
        return {"state": rec.state, "state_since": rec.state_since}

    # -- records

    def bump(self) -> None:
        self.rev += 1

    def next_number(self) -> int:
        self._number += 1
        return self._number

    def find(self, ref: str) -> Agent:
        """`host/key`, a key or a short id."""
        records = self.world.records.values()
        found = [r for r in records if ref in (data.ref_of(r), r.key)]
        found = found or [r for r in records if ids.sid(r.host, r.key) == ref]
        if not found:
            raise NotFound(f"no agent {ref!r}")
        if len(found) > 1:
            refs = tuple(sorted(data.ref_of(r) for r in found))
            raise Ambiguous(f"{ref!r} matches several agents", refs)
        return found[0]

    def change(
        self, key: str, new_state: str | None = None, *, event: str = "change", **fields: Any
    ) -> Agent:
        """Move an agent through the real state rules and announce it."""
        old = self.world.records[key]
        rec = state.advance(old, new_state or old.state, fields, now=self.stamp(), source="fixture")
        rec = replace(rec, rev=old.rev + 1)
        self.world.records[key] = rec
        self.bump()
        payload = {"key": key, "rev": rec.rev, "event": event}
        if rec.state != old.state:
            payload |= {"from": old.state, "to": rec.state}
            self.record_history("agent.state", rec, {"from": old.state, "to": rec.state})
        self.emit("agent.changed", payload, rec)
        return rec

    def add(self, rec: Agent) -> None:
        self.world.records[rec.key] = rec
        self.rows[rec.key] = transcripts.Rows()
        self.bump()
        self.emit("agent.added", added(rec), rec)
        self.record_history("agent.started", rec, {"kind": rec.kind})

    def record_history(self, kind: str, rec: Agent, fields: dict[str, Any]) -> None:
        # Times must differ: they are the cursors of the timeline.
        at = max(self.clock.now(), self._last_history + 0.000_002)
        self._last_history = at
        ref = data.ref_of(rec)
        self.world.timeline.append(
            TimelineEvent(
                iso(at),
                kind,
                ref,
                rec.host,
                self.world.assign.get(ref),
                fields,
                f"t-{len(self.world.timeline):04d}",
            )
        )

    # -- conversations

    def add_turn(self, key: str, role: str, text: str, **more: Any) -> str:
        rows = self.rows[key]
        ident = rows.next_id()
        number = len(rows.turns) + 1
        turn = Turn(ident, number, self.stamp(), role, text[: transcripts.TEXT_CAP], **more)
        self._put(key, turn)
        return ident

    def _put(self, key: str, turn: Turn) -> None:
        self._mod += 1
        self.rows[key].put(replace(turn, text=redact.text(turn.text)), self._mod)


def added(rec: Agent) -> dict[str, Any]:
    """The data of agent.added, as the record store journals it."""
    return {
        "key": rec.key,
        "rev": rec.rev,
        "kind": rec.kind,
        "cwd": rec.cwd,
        "model": rec.model,
        "origin": rec.origin,
    }
