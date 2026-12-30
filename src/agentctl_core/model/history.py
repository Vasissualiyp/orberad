"""The past of the fleet, and saved workspaces."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TimelineEvent:
    ts: str
    kind: str  # "agent.state" "agent.sent" "agent.message" ... or "x.<plugin>.<name>"
    ref: str | None = None
    host: str | None = None
    group: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    id: str = ""


@dataclass(frozen=True)
class Page:
    events: tuple[TimelineEvent, ...]
    cursor: str = ""  # pass back to continue
    more: bool = False
    start: str = ""  # window actually covered
    end: str = ""
    stale: tuple[str, ...] = ()  # machines whose part is missing, old or not indexed to the end
    titles: dict[str, str] = field(default_factory=dict)  # ref -> last known title of its events


@dataclass(frozen=True)
class Workspace:
    id: str
    name: str
    rev: int = 0
    root: dict[str, Any] = field(default_factory=dict)
    # tiling tree: {"type": "split", "dir": "h"|"v", "ratio": 0.5, "a": node, "b": node}
    #            | {"type": "panel", "id": "...", "panel": "<panel type>", "state": {...}}
    updated_at: str = ""
    x: dict[str, Any] = field(default_factory=dict)
