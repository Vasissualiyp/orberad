"""What a person channel (`auth.channels`) needs of the agent packages, and its handle."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn

from orberad.agents import rails, taps
from orberad.agents.shown import prompt
from orberad.auth.channels import Channel, Ports
from orberad.hosts import route
from orberad.kernel.errors import NotFound, Refused
from orberad.kernel.journal import Journal
from orberad.model import ids

if TYPE_CHECKING:
    from orberad.kernel.boot import Booted
    from orberad.model.types import Prompt


def _prompt(ref: str) -> Prompt | None:
    return prompt(route.get(ref, max_age=0))  # asked anew, wherever it runs


def _find(ref: str) -> str:
    record = route.get(ref)
    return ids.ref(record.host, record.key)


def _no_agents(*args: Any, **kwargs: Any) -> NoReturn:
    raise Refused("unsupported", "the made-up fleet of the fixture cannot be asked or answered")


def title_of(booted: Booted, channel: str) -> str | None:
    """The title of a contributed channel; None for one nobody contributed."""
    items = booted.points.items("core.person_channels")
    return next((item.title for item in items if item.id == channel), None)


def handle(booted: Booted, owner: str, channel: str, surface: str) -> Channel:
    if title_of(booted, channel) is None:
        raise NotFound(f"no person channel {channel!r}")
    fixture = any(entry.id == "fixture" for entry in booted.report)
    ports = Ports(
        paths=booted.paths,
        config=booted.config,
        clock=booted.clock,
        journal=Journal(booted.paths.journal_dir, clock=booted.clock),
        server=surface == "web",
        cli_actor=rails.cli_actor,
        find=_no_agents if fixture else _find,
        prompt=_no_agents if fixture else _prompt,
        mint=taps.mint,
        done=taps.done,
        answer=_no_agents if fixture else route.answer,
    )
    return Channel(owner, channel, ports)
