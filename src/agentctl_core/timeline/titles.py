"""The last known title of each agent of a lanes or page answer: from its record on this machine,
else from what the journal kept of it. No store of its own."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from agentctl_core.agents import records
from agentctl_core.model.card import known_title, short_title
from agentctl_core.model.history import TimelineEvent
from agentctl_core.model.stamp import senders
from agentctl_core.timeline.index import Index

SENT = ("agent.sent", "agent.message")


def titles(index: Index, refs: Iterable[str]) -> dict[str, str]:
    """ref -> title for the refs something is known about."""
    ctx = records.context()
    found: dict[str, str] = {}
    unknown = []
    for ref in set(refs):
        host, _, key = ref.partition("/")
        rec = ctx.store.get(key) if host == ctx.host else None
        if rec is not None and (title := known_title(rec)):
            found[ref] = title
        else:
            unknown.append(ref)
    if not unknown:
        return found
    named, sent = index.named(unknown)
    for ref in unknown:
        # What was written when the agent was removed is the last word on it.
        title = (
            named.get((ref, "agent.removed"), {}).get("title")
            or named.get((ref, "agent.renamed"), {}).get("name")
            or named.get((ref, "agent.started"), {}).get("title")
            or short_title(sent.get(ref, ""))
        )
        if title:
            found[ref] = title
    return found


def named_refs(events: Iterable[TimelineEvent]) -> Iterator[str]:
    """The agents a page of events names: theirs, and the senders its sent messages say."""
    for event in events:
        if event.ref:
            yield event.ref
        if event.kind in SENT:
            yield from senders([str(event.data.get("text") or "")])
