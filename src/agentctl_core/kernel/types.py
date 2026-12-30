"""The types the kernel itself hands out: what happened and who acts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any] = field(default_factory=dict)  # ids and small values
    scope: str | None = None  # "host/key" of the agent concerned, else None
    ts: str = ""  # filled by Journal/Bus when empty
    origin: str = ""  # surface or "plugin:<id>" that caused it
    id: str = ""  # "<day>:<offset>" once read from the journal


@dataclass(frozen=True)
class Actor:
    """Who acts. Rails decide from this alone (8.4)."""

    surface: str  # one of SURFACES or "plugin:<id>"
    # a person acting now: CLI outside any agent, or web session + explicit click/key
    human: bool = False
    agent: str | None = None  # "host/key" when an agent acts (MCP, or the CLI inside an agent)
    device: str | None = None  # web device id
    via: str | None = None  # "click" | "key" for a human web action
    role: str = "owner"  # "owner" | "viewer"
    hop: int = 0  # an agent of another machine: the hop its message carries; 0 when not said
