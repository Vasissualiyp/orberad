"""What a person or agent names when reading history, and which group every agent is in now.
History is stored without groups; whoever reads it asks here, so a moved agent's past moves with
it."""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from agentctl_core import groups
from agentctl_core.hosts import fleet, route
from agentctl_core.kernel.errors import Refused

UNGROUPED = "__none"
_SINCE = re.compile(r"([0-9]{1,8})([mhd])\Z")
_UNITS = {"m": 60, "h": 3600, "d": 86400}

_lock = threading.Lock()
# (when read, ref -> group id of every card, the refs of dead ones)
_held: tuple[float, dict[str, str | None], frozenset[str]] | None = None


def _state(max_age: float) -> tuple[dict[str, str | None], frozenset[str]]:
    global _held  # noqa: PLW0603 - one short-lived copy per process
    with _lock:
        if _held and time.monotonic() - _held[0] <= max_age:
            return _held[1], _held[2]
    view = groups.annotate(fleet.snapshot(all=True, max_age=max_age))
    found = {card.ref: card.group_id for card in view.cards}
    dead = frozenset(card.ref for card in view.cards if card.state == "dead")
    with _lock:
        _held = (time.monotonic(), found, dead)
    return found, dead


def group_map(*, max_age: float = 5.0) -> dict[str, str | None]:
    """ref -> group id of every current card; a ref that is not in it has no card any more."""
    return dict(_state(max_age)[0])


def members(group: str) -> list[str]:
    """The refs in `group`; "__none" stands for the living agents in no group."""
    found, dead = _state(5.0)
    if group == UNGROUPED:
        return [ref for ref, gid in found.items() if gid is None and ref not in dead]
    return [ref for ref, gid in found.items() if gid == group]


def find(group: str) -> str:
    """The id of the group that has this id or name."""
    if group == UNGROUPED:
        return group
    known = groups.view().groups
    wanted = group.casefold()
    found = [g.id for g in known if g.id == group] or [
        g.id for g in known if g.name.casefold() == wanted
    ]
    if not found:
        raise Refused("bad_request", f"no group {group[:80]!r}")
    return found[0]


def since_seconds(text: str, most: int) -> int:
    """ "30m", "24h" or "7d" as seconds, at most `most`."""
    found = _SINCE.match(text)
    value = int(found[1]) * _UNITS[found[2]] if found else 0
    if not 0 < value <= most:
        raise Refused(
            "bad_request", f"since is like 30m, 24h or 7d, at most {most // 86400}d: {text[:20]!r}"
        )
    return value


def scope_of(target: str | None, group: str | None, host: str | None) -> str | None:
    """The scope for what a person or agent named (one of an agent, a group id or name, a
    machine), or None for everything. An unknown agent is NotFound."""
    if sum(value is not None for value in (target, group, host)) > 1:
        raise Refused("bad_request", "name an agent, a group or a host, not several")
    if target is not None:
        rec = route.resolve(target)
        return f"{rec.host}/{rec.key}"
    if group is not None:
        return f"group:{find(group)}"
    return None if host is None else f"host:{host}"


def forget() -> None:
    """Drop the held copy (tests)."""
    global _held  # noqa: PLW0603
    with _lock:
        _held = None


def fill(found: Any, gmap: Mapping[str, str | None]) -> Any:
    """Events: a list with each group set. A lanes object: each lane's `group` and `gone` set,
    and the lanes in the order they are shown."""
    if isinstance(found, Mapping):
        return {**found, "lanes": _lanes(found["lanes"], gmap)}
    return [replace(event, group=gmap.get(event.ref or "")) for event in found]


def _lanes(lanes: Iterable[Mapping[str, Any]], gmap: Mapping[str, str | None]) -> list[dict]:
    rows = [
        {**lane, "group": gmap.get(lane["ref"]), "gone": lane["ref"] not in gmap} for lane in lanes
    ]
    names = {}
    if any(row["group"] for row in rows):
        names = {g.id: g.name.casefold() for g in groups.view().groups}

    def order(row: dict) -> tuple:
        gid = row["group"]
        first = min((item[0] for item in (*row["segs"], *row["marks"])), default=0)
        return (row["gone"], gid is None, names.get(gid, ""), gid or "", first, row["ref"])

    return sorted(rows, key=order)
