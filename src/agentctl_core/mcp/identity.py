"""Which agent is calling, and its stamp on the messages it sends."""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field

from agentctl_core.agents import records
from agentctl_core.agents import stamp as stamps
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent

KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


@dataclass(frozen=True)
class Caller:
    actor: Actor  # Actor("mcp", human=False, agent=<ref or "unknown">, role="owner")
    ref: str | None  # "host/key", None when unknown
    record: Agent | None
    # set by the server when the call is cancelled or the client is gone
    cancelled: threading.Event | None = field(default=None, compare=False)


def caller(env: Mapping[str, str] | None = None) -> Caller:
    """The agent named by ACTL_AGENT, when this machine has its record.

    This keeps honest agents apart. It is no defence against one that sets the variable itself:
    it has a shell of the same user anyway.
    """
    key = (os.environ if env is None else env).get("ACTL_AGENT", "")
    if KEY_RE.match(key):
        context = records.context()
        record = context.store.get(key)
        if record is not None and record.kind != "tmux":
            ref = ids.ref(context.host, key)
            return Caller(Actor("mcp", human=False, agent=ref), ref, record)
    return Caller(Actor("mcp", human=False, agent="unknown"), None, None)


def stamp(caller: Caller, text: str) -> str:
    """`text` with the sender in front of it, one hop further than what the sender was told."""
    return stamps.stamp(caller.ref, caller.record, text)
