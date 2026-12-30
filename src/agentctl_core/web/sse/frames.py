"""The text of server-sent frames, and what changed between two views of the fleet and of a
conversation."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from agentctl_core import INTERFACE_VERSION
from agentctl_core.kernel.about import LICENSE
from agentctl_core.kernel.clock import iso
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Event, Fleet, Turn, TurnPage
from agentctl_core.web import render
from agentctl_core.web.hostfields import short

RETRY = "retry: 3000\n\n"
KEEPALIVE = ": keepalive\n\n"
# parts of a fleet besides the cards that a delta repeats when they change
EXTRAS = ("groups", "hosts", "projects", "projects_rev", "layout", "layout_rev", "x")
# lists whose rows a delta sends alone (as `<name>_changed`) while ids and order stay
KEYED = {"groups": "id", "hosts": "name"}


def frame(event: str, data: Any, ident: str | None = None) -> str:
    """One frame; the data is a single line of JSON."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    head = f"id: {ident}\n" if ident else ""
    return f"{head}event: {event}\ndata: {text}\n\n"


Devices = frozenset[str] | None  # the devices a frame is for; None: every device


def addressed(event: Event) -> tuple[str, Any, Devices] | None:
    """(frame name, data, the devices it is for) of `workspace.changed` and `notify.raised`."""
    if event.name == "workspace.changed":
        data = {k: event.data[k] for k in ("id", "rev", "device") if k in event.data}
        if event.data.get("op") == "delete":
            data["deleted"] = True
        return "workspace", data, None
    note, to = event.data.get("note"), event.data.get("to")
    if not isinstance(note, dict) or not isinstance(to, (list, tuple)):
        return None
    return "notify", note, frozenset(to)


def hello(app: Any, device: str, role: str, now: float) -> dict[str, Any]:
    """The data of the frame that opens a stream."""
    return {
        "epoch": app.backend.epoch,
        "interface": INTERFACE_VERSION,
        "version": app.version,
        "license": LICENSE,
        "build": app.build,
        "device": {"id": device, "role": role},
        "server_time": iso(now),
    }


def turn_dict(turn: Turn) -> dict[str, Any]:
    """A turn as browsers get it: with its text rendered."""
    if turn.marker == "screen":  # a terminal capture, not markdown
        html = render.screen(turn.text)
    elif turn.role != "tool":
        html = render.markdown(turn.text)
    elif turn.text.startswith(("diff --git ", "--- ", "@@ ")):
        html = render.diff(turn.text)
    else:
        html = render.markdown("```\n" + turn.text.replace("```", "'''") + "\n```")
    return to_dict(replace(turn, html=html))


class Readers(Protocol):
    device: str
    every: bool  # also wants the cards that are not main
    watched: tuple[str, ...]
    role: str  # of the stream's device


@dataclass(frozen=True)
class Entry:
    """A numbered frame as kept for resuming."""

    n: int
    every: str
    main: str  # for streams without `all=1`
    agent: str | None  # only for streams watching it
    role: str = "viewer"  # "owner": only for streams of owner devices
    devices: Devices = None  # only for streams of these devices

    def text(self, stream: Readers) -> str | None:
        if self.agent is not None and self.agent not in stream.watched:
            return None
        if self.role != "viewer" and stream.role != self.role:  # noqa: PLR1714 - short-circuit
            return None
        if self.devices is not None and stream.device not in self.devices:
            return None
        return self.every if stream.every else self.main


@dataclass
class Track:
    """What has been published of one conversation."""

    cursor: str = ""
    seen: dict[str, str] = field(default_factory=dict)  # turn id -> its data as a frame

    def take(self, page: TurnPage, *, keep: int) -> list[dict[str, Any]]:
        """The turns of `page` that are new or changed; they count as published from here on."""
        if page.reset:
            self.seen.clear()
        changed = []
        for turn in page.turns:
            data = turn_dict(turn)
            text = frame("turn", data)
            if self.seen.get(turn.id) != text:
                self.seen[turn.id] = text
                changed.append(data)
        for stale in list(self.seen)[:-keep]:
            del self.seen[stale]
        self.cursor = page.cursor
        return changed


@dataclass(frozen=True)
class View:
    """The fleet as last sent: every card (subagents included), ranked, in its JSON form."""

    cards: Mapping[str, dict[str, Any]]
    extras: Mapping[str, Any]
    rev: int

    @classmethod
    def of(cls, fleet: Fleet) -> View:
        cards = {c.ref: to_dict(c) for c in fleet.cards}
        fleet = replace(fleet, hosts=short(fleet.hosts))
        return cls(cards, {name: to_dict(getattr(fleet, name)) for name in EXTRAS}, fleet.rev)

    def hidden(self) -> int:
        return sum(1 for card in self.cards.values() if not card["main"])

    def snapshot(self, every: bool, *, same: bool = False) -> dict[str, Any]:
        """The data of the first `fleet` frame; `same`: the client keeps what it has."""
        cards = [c for c in self.cards.values() if every or c["main"]]
        out = {"snapshot": True, "upsert": [] if same else cards, "remove": [], "rev": self.rev}
        out["hidden_count"] = 0 if every else self.hidden()
        if same:
            out["same"] = True
        else:
            out.update(self.extras)
        return out


def _ageless(value: Any) -> Any:
    """Hosts without the age of their data, which changes all the time."""
    return [{k: v for k, v in host.items() if k != "age_s"} for host in value]


def _rows(was: list[dict[str, Any]], now: list[dict[str, Any]], key: str) -> list | None:
    """The rows of `now` that differ from `was`, or None when rows came, went or moved."""
    if [row[key] for row in was] != [row[key] for row in now]:
        return None
    return [new for old, new in zip(was, now, strict=True) if old != new]


def delta(old: View, new: View) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(data for streams with every card, data for streams with main cards only), or None."""
    changed = [c for ref, c in new.cards.items() if old.cards.get(ref) != c]
    gone = [ref for ref in old.cards if ref not in new.cards]
    extras = {}
    for name in EXTRAS:
        was, now = old.extras[name], new.extras[name]
        if name == "hosts":
            was, now = _ageless(was), _ageless(now)
        if was == now:
            continue
        rows = _rows(was, now, KEYED[name]) if name in KEYED else None
        if rows is None:
            extras[name] = new.extras[name]
        else:
            fresh = {row[KEYED[name]]: row for row in new.extras[name]}
            extras[f"{name}_changed"] = [fresh[row[KEYED[name]]] for row in rows]
    if not changed and not gone and not extras:
        return None
    every = {"snapshot": False, "upsert": changed, "remove": gone, "rev": new.rev}
    every |= {"hidden_count": 0, **extras}
    was_main = {ref for ref, c in old.cards.items() if c["main"]}
    demoted = [c["ref"] for c in changed if not c["main"] and c["ref"] in was_main]
    main = every | {
        "upsert": [c for c in changed if c["main"]],
        "remove": [ref for ref in gone if ref in was_main] + demoted,
        "hidden_count": new.hidden(),
    }
    return every, main
