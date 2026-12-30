"""The line that says which agent a message comes from, so that none passes as the person's."""

from __future__ import annotations

import unicodedata

from agentctl_core.agents import records
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids
from agentctl_core.model.stamp import STAMP, STAMP_RE, UNKNOWN
from agentctl_core.model.types import Actor, Agent

MAX_HOPS = 3
TEXT_MAX = 4000


def hop_of(rec: Agent | None) -> int:
    """The hop of the message `rec` is working on; 0 when a person typed it."""
    found = STAMP_RE.match(rec.last_prompt or "") if rec is not None else None
    return int(found[2]) if found else 0


def sender(actor: Actor) -> dict[str, object]:
    """`{"from", "hop"}` of a message the agent `actor` names; {} for a person or an unknown agent.

    Read from the actor alone, never from the text. An agent of this machine counts from its
    record; one of another machine is what that machine says.
    """
    host, key = ids.parse_ref(actor.agent) if actor.agent else (None, "")
    if host is None or not ids.valid_key(key):
        return {}
    context = records.context()
    if host != context.host:
        return {"from": actor.agent, "hop": min(max(actor.hop, 1), MAX_HOPS)}
    rec = context.store.get(key)
    if rec is None:  # the stamp says "unknown" for it too
        return {}
    return {"from": actor.agent, "hop": min(hop_of(rec) + 1, MAX_HOPS)}


def stamp(ref: str | None, rec: Agent | None, text: str) -> str:
    """`text` with the sender in front of it, one hop further than what the sender was told."""
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")
    if not text.strip() or len(text) > TEXT_MAX:
        raise Refused("bad_request", f"a message has 1 to {TEXT_MAX} characters")
    hop = hop_of(rec) + 1
    if hop > MAX_HOPS:
        raise Refused("hop_limit", "too many hops between agents; wait for the person")
    return STAMP.format(ref=ref or UNKNOWN, hop=hop) + "\n" + text


def from_actor(actor: Actor, text: str) -> str:
    """What a command line sends: a person's text as it is, an agent's with its stamp."""
    if actor.agent is None:
        return text
    host, key = ids.parse_ref(actor.agent)
    context = records.context()
    rec = context.store.get(key) if host == context.host and ids.valid_key(key) else None
    return stamp(actor.agent if rec else None, rec, text)
