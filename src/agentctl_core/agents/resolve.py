"""Find one agent from what a person or another agent typed."""

from __future__ import annotations

from collections.abc import Iterable

from agentctl_core.kernel.errors import Ambiguous, NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Agent


def resolve(text: str, records: Iterable[Agent], *, host: str) -> Agent:
    """`host/key`, else a key, else a sid, else a name (`host/name`, a name, a unique prefix)."""
    from agentctl_core.agents import names  # names imports records, which imports this module

    records = list(records)
    head, slash, tail = text.partition("/")
    if slash:
        if head != host:
            raise Refused("unsupported", "other machines are planned")
        matches = [r for r in records if r.key == tail and r.host == host]
    else:
        matches = [r for r in records if r.key == text] or [
            r for r in records if ids.sid(r.host, r.key) == text
        ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        refs = tuple(sorted(ids.ref(r.host, r.key) for r in matches))
        raise Ambiguous(f"{text!r} matches several agents: {', '.join(refs)}", refs)
    named = names.lookup(text, records, host=host)
    if len(named) == 1:
        return named[0]
    if named:
        refs = tuple(sorted(ids.ref(r.host, r.key) for r in named))
        listed = ", ".join(sorted(f"{r.name} ({ids.ref(r.host, r.key)})" for r in named))
        raise Ambiguous(f"{text!r} matches {listed}", refs)
    raise NotFound(f"no agent {text!r}")
