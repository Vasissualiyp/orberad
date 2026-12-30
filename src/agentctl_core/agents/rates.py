"""How often agents may do things, counted in one file so that all their servers and command lines
agree. The MCP tools and the commands an agent runs take from the same buckets; people are never
counted."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta

from agentctl_core.agents import records
from agentctl_core.kernel.errors import RateLimited
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Actor

# kind -> (how many, within how many seconds)
LIMITS = {
    "pair": (6, 600.0),
    "send": (40, 3600.0),
    "kill": (10, 3600.0),
    "rename": (10, 3600.0),
    "group": (40, 3600.0),
    "sweep": (3, 3600.0),
}
KEYS_MAX = 500
PLUGIN_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\.[a-z0-9_.-]{1,40}")


def _store() -> JsonStore:
    context = records.context()
    path = context.paths.state_dir / "mcp-rates.json"
    return JsonStore(path, default=lambda: {"hits": {}, "starts": {}}, clock=context.clock)


def take(kind: str, who: str, other: str = "") -> None:
    """Count one `kind` by `who` (towards `other`), or raise RateLimited."""
    most, window = LIMITS[kind]
    _take(f"{kind}:{who}>{other}" if other else f"{kind}:{who}", most, window)


def take_named(name: str, key: str, most: int, per_s: float) -> None:
    """A plugin's own counter `<owner>.<what>`, shared by every process of this machine: one
    more for `key` within `per_s` seconds, or RateLimited when `most` were counted already."""
    if not PLUGIN_NAME.fullmatch(name) or not isinstance(key, str) or not 0 < len(key) <= 200:
        raise ValueError(f"not a counter name and key: {name!r}, {key!r}")
    if not (isinstance(most, int) and 1 <= most <= 10_000 and 1 <= per_s <= 86_400):
        raise ValueError("most is 1-10000 and per_s 1-86400 seconds")
    _take(f"{name}@{per_s:g}:{key}", most, float(per_s))


def _span(name: str) -> float:
    kind = name.partition(":")[0]
    if "@" in kind:  # a plugin's counter carries its window
        try:
            return float(kind.rpartition("@")[2])
        except ValueError:
            return 0.0
    return LIMITS.get(kind, (0, 0.0))[1]


def _take(key: str, most: int, window: float) -> None:
    now = records.context().clock.now()

    def change(data: dict) -> dict:
        hits = {}
        for name, times in data.get("hits", {}).items():
            span = _span(name)
            if kept := [t for t in times if t > now - span]:
                hits[name] = kept
        mine = hits.get(key, [])
        if len(mine) >= most:
            raise RateLimited(max(1, math.ceil(mine[0] + window - now)))
        hits[key] = [*mine, now]
        for name in sorted(hits, key=lambda n: hits[n][-1])[: max(0, len(hits) - KEYS_MAX)]:
            del hits[name]
        return {**data, "hits": hits}

    _store().update(change)


def take_by(kind: str, actor: Actor, other: str = "") -> None:
    """`take` for the actor of a command line: an agent is counted, a person never."""
    if actor.agent is not None:
        take(kind, actor.agent, other)


def take_message(actor: Actor, target: str) -> None:
    """One message from an agent to the agent `target` (a resolved ref): 6 to one agent in 10
    minutes, 40 in all in an hour."""
    take_by("pair", actor, target)
    take_by("send", actor)


def take_start(cap: int) -> None:
    """Count one agent started today (UTC); `cap` 0 means there is no limit."""
    if cap <= 0:
        return
    now = datetime.fromtimestamp(records.context().clock.now(), UTC)
    today = now.date()
    oldest = (today - timedelta(days=2)).isoformat()

    def change(data: dict) -> dict:
        starts = {day: n for day, n in data.get("starts", {}).items() if day >= oldest}
        count = starts.get(today.isoformat(), 0)
        if count >= cap:
            midnight = datetime.combine(today + timedelta(days=1), datetime.min.time(), UTC)
            raise RateLimited(max(1, math.ceil((midnight - now).total_seconds())))
        return {**data, "starts": {**starts, today.isoformat(): count + 1}}

    _store().update(change)
