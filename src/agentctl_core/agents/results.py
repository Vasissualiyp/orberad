"""Results of agent operations that the model does not declare."""

from __future__ import annotations

from dataclasses import dataclass

from agentctl_core.model.types import Card


@dataclass(frozen=True)
class WaitResult:
    done: tuple[Card, ...] = ()
    pending: tuple[Card, ...] = ()
    timed_out: bool = False


@dataclass(frozen=True)
class RunResult:
    card: Card
    state: str
    text: str = ""
    timed_out: bool = False
    out_path: str | None = None


@dataclass(frozen=True)
class BootResult:
    """What the unattended revive after a reboot did."""

    started: tuple[Card, ...] = ()
    failed: tuple[dict[str, str], ...] = ()  # [{"ref", "why"}]
    pending: int = 0  # left for a person
    skipped: str = ""  # why nothing was done
    would_start: tuple[Card, ...] = ()  # dry run
