"""Search in the conversations of the agents here."""

from __future__ import annotations

import time
from collections.abc import Collection, Iterator

from agentctl_core.agents import records
from agentctl_core.agents.grep import FILE_BYTES, SECONDS, snippet
from agentctl_core.harness import registry
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Agent, SearchHit, SearchResult, Turn


def _turns(rec: Agent, deadline: float) -> Iterator[Turn | None]:
    """The turns of a record, newest page first; None when a budget ends before the start."""
    harness, before, read = registry.get(rec.kind), None, 0
    while True:
        page = harness.transcript(rec, None, 200, before=before)
        for turn in reversed(page.turns):
            read += len(turn.text)
            yield turn
        if not page.truncated_before or page.first in (before, ""):
            return
        before = page.first
        if read > FILE_BYTES or time.monotonic() > deadline:
            yield None
            return


def search(query: str, *, refs: Collection[str] | None = None, limit: int = 50) -> SearchResult:
    words = tuple(dict.fromkeys(w for w in query.lower().split() if len(w) >= 3))[:4]
    if not words:
        raise Refused("bad_request", "search for a word of 3 or more characters")
    chosen = records.list_agents() if refs is None else [records.fetch(ref) for ref in refs]
    chosen.sort(key=lambda r: r.last_event_at or "", reverse=True)
    deadline, partial, hits = time.monotonic() + SECONDS, False, []
    for rec in chosen:
        if time.monotonic() > deadline:
            partial = True
            break
        try:
            for turn in _turns(rec, deadline):
                if turn is None:
                    partial = True
                    continue
                if turn.role not in ("user", "assistant"):
                    continue
                text = redact.text(turn.text)  # hidden text is never confirmed by a hit
                lower = text.lower()
                found = tuple(w for w in words if w in lower)
                if found:
                    shown = snippet(text, min(lower.find(w) for w in found))
                    ref = ids.ref(rec.host, rec.key)
                    hits.append(SearchHit(ref, turn.id, shown, turn.ts, found))
        except NotFound:  # nothing to read: no transcript and no pane
            continue
        except (ActlError, OSError):
            partial = True
    hits.sort(key=lambda h: (-parse(h.ts), h.ref, h.turn))
    limit = max(1, min(limit, 200))
    return SearchResult(tuple(hits[:limit]), partial or len(hits) > limit)
