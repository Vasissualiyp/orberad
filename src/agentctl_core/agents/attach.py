"""The command that shows an agent's terminal."""

from __future__ import annotations

import shlex
from collections.abc import Iterable
from typing import Any

from agentctl_core.agents import records
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Agent

_openers: dict[str, Any] = {}  # id -> AttachOpener, the contributed core.attach_openers


def install_openers(items: Iterable[Any]) -> None:
    _openers.update({item.id: item for item in items})


def command(ref: str | Agent, *, here: bool = False) -> list[str]:
    """The configured opener, else the configured template, else tmux itself; with `here` tmux
    itself, whatever is configured."""
    rec = records.fetch(ref)
    loc = rec.tmux
    if rec.state == "dead" or loc is None or not loc.pane_id:
        raise Refused("dead", "the agent has no terminal")
    config = records.context().config
    if not here and (opener := config.get("attach.opener", "")):
        if opener not in _openers:
            raise NotFound(f"no attach opener {opener!r}")
        return list(_openers[opener].command(rec))
    target = f"{loc.session}:{loc.window}"
    base = [records.server_of(rec).tmux_bin, "-S", loc.socket, "attach-session", "-t", target]
    template = config.get("attach.command", "")
    if here or not template:
        return base
    values = {
        "{socket}": loc.socket,
        "{session}": loc.session,
        "{window}": str(loc.window),
        "{ref}": ids.ref(rec.host, rec.key),
    }
    argv: list[str] = []
    for word in shlex.split(template):
        argv += base if word == "{attach}" else [_filled(word, values)]
    return argv


def _filled(word: str, values: dict[str, str]) -> str:
    for name, value in values.items():
        word = word.replace(name, value)
    return word
