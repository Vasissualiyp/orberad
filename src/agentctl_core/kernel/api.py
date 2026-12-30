"""What a contributor's register() receives. Changes to the registry are recorded, then applied
by boot; services can be used only when boot has finished."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from agentctl_core.kernel import log
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.clock import Clock
from agentctl_core.kernel.config import Config, View, merge
from agentctl_core.kernel.errors import BootError, FrozenError, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Actor, Event

if TYPE_CHECKING:
    from agentctl_core.kernel.boot import Booted

Settings = View
_ACTION = re.compile(r"[a-z0-9][a-z0-9_.-]{0,59}")
_STORE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\Z")


class State:
    """Shared by the recorders of one boot: the real registry once boot is over."""

    def __init__(self) -> None:
        self.booted: Booted | None = None
        self.surface = "core"
        # (api, surface, action, target, outcome) -> None, given by a contributor of core
        self.audit: Callable[..., None] | None = None
        # (owner, channel, surface) -> the handle of a person channel, from a contributor of core
        self.persons: Callable[..., Any] | None = None


class PointsRecorder:
    def __init__(self, calls: list, state: State) -> None:
        self._calls, self._state = calls, state

    def define(
        self,
        name: str,
        item_type: type | None,
        key: str | tuple[str, ...] | None = None,
        validate: Callable[[Any, str], None] | None = None,
        doc: str = "",
    ) -> None:
        self._open()
        kwargs = {"key": key, "validate": validate, "doc": doc}
        self._calls.append(("define", (name, item_type), kwargs))

    def contribute(self, name: str, item: Any) -> None:
        self._open()
        self._calls.append(("contribute", (name, item), {}))

    def _open(self) -> None:
        if self._state.booted is not None:
            raise FrozenError("extension points are frozen")


class ServicesRecorder:
    def __init__(self, calls: list, state: State) -> None:
        self._calls, self._state = calls, state

    def provide(self, name: str, obj: Any, *, version: str) -> None:
        if self._state.booted is not None:
            raise FrozenError("services are frozen")
        self._calls.append(("provide", (name, obj), {"version": version}))

    def get(self, name: str, spec: str = "") -> Any | None:
        return self._real().get(name, spec)

    def require(self, name: str, spec: str = "") -> Any:
        return self._real().require(name, spec)

    def _real(self) -> Any:
        if self._state.booted is None:
            raise BootError("services can be used only after boot; use on_ready")
        return self._state.booted.services


class BusRecorder:
    def __init__(self, bus: Bus, state: State) -> None:
        self._bus, self._state = bus, state
        self._waiting: list[_Pending] = []

    def subscribe(
        self, pattern: str, fn: Callable[[Event], None], *, name: str = ""
    ) -> Callable[[], None]:
        if self._state.booted is not None:
            return self._bus.subscribe(pattern, fn, name=name)
        pending = _Pending(pattern, fn, name)
        self._waiting.append(pending)
        return pending.cancel

    def publish(self, event: Event) -> None:
        if self._state.booted is None:
            raise BootError("events can be published only after boot")
        self._bus.publish(event)

    def activate(self) -> None:
        for pending in self._waiting:
            pending.start(self._bus)


class _Pending:
    def __init__(self, pattern: str, fn: Callable[[Event], None], name: str) -> None:
        self.args = (pattern, fn, name)
        self.cancelled = False
        self.unsubscribe: Callable[[], None] | None = None

    def start(self, bus: Bus) -> None:
        pattern, fn, name = self.args
        if not self.cancelled:
            self.unsubscribe = bus.subscribe(pattern, fn, name=name)

    def cancel(self) -> None:
        self.cancelled = True
        if self.unsubscribe:
            self.unsubscribe()


class Api:
    owner: str
    contributor: str
    points: PointsRecorder
    services: ServicesRecorder
    bus: BusRecorder
    settings: Settings
    log: logging.Logger
    paths: Paths
    clock: Clock
    actor: Actor

    def __init__(
        self,
        *,
        owner: str,
        contributor: str,
        paths: Paths,
        config: Config,
        bus: Bus,
        clock: Clock,
        state: State,
    ) -> None:
        self.owner, self.contributor = owner, contributor
        self._owner = owner  # what a person channel is bound to
        self.paths, self.clock = paths, clock
        self.calls: list[tuple[str, tuple, dict]] = []  # (op, args, kwargs), for boot
        self.ready: list[Callable[[Booted], None]] = []
        self.points = PointsRecorder(self.calls, state)
        self.services = ServicesRecorder(self.calls, state)
        self.bus = BusRecorder(bus, state)
        self._state = state
        self.settings = _settings(owner, paths, config)
        self.log = log.get(owner)
        surface = "core" if owner == "core" else f"plugin:{owner}"
        self.actor = Actor(surface=surface)

    def store(self, name: str) -> JsonStore:
        """<state>/plugins/<owner>/<name>.json"""
        if not _STORE_NAME.match(name):
            raise ValueError(f"not a store name: {name!r}")
        path = self.paths.plugin_state_dir / self.owner / f"{name}.json"
        return JsonStore(path, clock=self.clock)

    def journal(self) -> Journal:
        return Journal(self.paths.journal_dir, clock=self.clock)

    def audit(self, action: str, *, target: str | None = None, outcome: str = "ok") -> None:
        """One line of the audit log, action `x.<owner>.<action>`; who did it is told by core."""
        if not _ACTION.fullmatch(action):
            raise ValueError(f"not an audit action: {action!r}")
        if outcome not in ("ok", "error", "denied"):
            raise ValueError(f"not an outcome: {outcome!r}")
        if self._state.audit is not None:
            line = f"x.{self.owner}.{action}"
            self._state.audit(self, self._state.surface, line, target, outcome)

    def person_channel(self, channel: str) -> Any:
        """The handle of this plugin's own person channel `channel` (auth.channels.Channel),
        after boot. NotFound when no `core.person_channels` item has that id."""
        if self._state.booted is None:
            raise BootError("person channels can be used only after boot; use on_ready")
        if not channel.startswith(f"{self._owner}."):
            raise ValueError(f"not a channel of {self._owner}: {channel!r}")
        if self._state.persons is None:
            raise Refused("unsupported", "this process has no person channels")
        return self._state.persons(self._owner, channel, self._state.surface)

    def on_ready(self, fn: Callable[[Booted], None]) -> None:
        """fn(booted) runs after the freeze, in boot order."""
        if self._state.booted is not None:
            raise FrozenError("boot is over")
        self.ready.append(fn)


def _settings(owner: str, paths: Paths, config: Config) -> Settings:
    """This owner's config section (all of it for core) overlaid with settings.json."""
    base = dict(config) if owner == "core" else config.section(f"plugins.{owner}")
    items = JsonStore(paths.state_dir / "settings.json").read().get("items")
    changed = items.get(owner) if isinstance(items, dict) else None
    return Settings(merge(base, changed if isinstance(changed, dict) else {}))
