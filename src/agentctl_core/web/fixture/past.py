"""Past work in the made-up fleet: the timeline, searching conversations and the sessions to
resume."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model import state
from agentctl_core.model.card import known_title
from agentctl_core.model.types import (
    Agent,
    Page,
    SearchHit,
    SearchResult,
    Session,
    SessionList,
    TimelineEvent,
)
from agentctl_core.timeline.dbfile import id_key
from agentctl_core.timeline.lanes import build, word
from agentctl_core.timeline.query import decode_cursor, encode_cursor, glyphs
from agentctl_core.timeline.titles import named_refs
from agentctl_core.web.fixture import data
from agentctl_core.web.fixture.views import api, bad

SNIPPET = 160
TERMS_MAX, TERM_MIN = 4, 3


def terms_of(query: str) -> tuple[str, ...]:
    words = [w for w in query.lower().split() if len(w) >= TERM_MIN]
    if not words:
        raise bad(f"search for a word of {TERM_MIN} or more characters")
    return tuple(dict.fromkeys(words))[:TERMS_MAX]


def _snippet(text: str, words: tuple[str, ...]) -> str:
    flat = " ".join(redact.text(text).split())
    at = min((i for w in words if (i := flat.lower().find(w)) >= 0), default=0)
    return flat[max(0, at - 40) :][:SNIPPET]


class Past:
    """Mixed into FixtureBackend, which holds the world."""

    def _in_scope(self, scope: str | None) -> list[Agent]:
        records = list(self.world.records.values())
        if not scope:
            return records
        if scope.startswith("group:"):
            return [r for r in records if self.world.assign.get(data.ref_of(r)) == scope[6:]]
        if scope.startswith("host:"):
            return [r for r in records if r.host == scope[5:]]
        return [self.find(scope)]

    @api
    def search(self, query: str, *, scope: str | None = None, limit: int = 50) -> SearchResult:
        wanted = terms_of(query)
        hits, partial = [], False
        for rec in self._in_scope(scope):
            if not self.host_up[rec.host]:
                partial = True
                continue
            for turn in self.rows[rec.key].turns:
                if turn.role not in ("user", "assistant"):
                    continue
                found = tuple(w for w in wanted if w in turn.text.lower())
                if found:
                    snippet = _snippet(turn.text, found)
                    hits.append(SearchHit(data.ref_of(rec), turn.id, snippet, turn.ts, found))
        hits.sort(key=lambda h: (-parse(h.ts), h.ref, h.turn))
        limit = max(1, min(limit, 200))
        return SearchResult(tuple(hits[:limit]), partial or len(hits) > limit)

    @api
    def sessions(
        self,
        *,
        host: str | None = None,
        kind: str | None = None,
        cwd: str | None = None,
        query: str | None = None,
        limit: int = 50,
    ) -> SessionList:
        if host:
            self.need_host(host)
        held = [
            Session(
                r.kind,
                r.host,
                r.session_id,
                r.cwd,
                redact.text(self.card(r).title),
                r.last_event_at,
                data.ref_of(r),
            )
            for r in self.world.records.values()
            if r.session_id and not r.parent
        ]
        ids = {s.session_id for s in held}
        rows = held + [s for s in self.world.past if s.session_id not in ids]
        folder = None if not cwd else cwd.replace("~", data.HOME, 1).rstrip("/")
        needle = (query or "").lower()
        found = [
            s
            for s in rows
            if (not host or s.host == host)
            and (not kind or s.kind == kind)
            and (folder is None or f"{s.cwd}/".startswith(f"{folder}/"))
            and (needle in s.title.lower() or needle in s.cwd.lower())
        ]
        partial = any(not self.host_up[s.host] for s in found)
        found = [s for s in found if self.host_up[s.host]]
        found.sort(key=lambda s: (-parse(s.ts), s.session_id))
        limit = max(1, min(limit, 200))
        return SessionList(tuple(found[:limit]), partial or len(found) > limit)

    # -- the timeline

    @api
    def timeline(
        self,
        scope: str | None,
        start: str,
        end: str,
        kinds: Sequence[str] | None,
        limit: int,
        *,
        cursor: str = "",
    ) -> Page:
        for value in (start, end):
            if value and not parse(value):
                raise bad(f"not a time: {value}")
        before = decode_cursor(cursor)
        low, high = parse(start) if start else 0.0, parse(end) if end else float("inf")
        wanted = self._scope(scope)

        def key(e: TimelineEvent) -> tuple[float, tuple[str, int]]:
            return parse(e.ts), id_key(e.id or "")

        bound = before and (before[0], id_key(before[1]))
        found = [
            e
            for e in self.world.timeline
            if low <= parse(e.ts) < high
            and (not kinds or e.kind in kinds)
            and wanted(e)
            and (not bound or key(e) < bound)
        ]
        found.sort(key=key, reverse=True)  # newest first, as the real one
        limit = max(1, min(limit, 1000))
        more = len(found) > limit
        last = found[limit - 1] if more else None
        return Page(
            tuple(found[:limit]),
            titles=self._titles(named_refs(found[:limit])),
            cursor=encode_cursor(parse(last.ts), last.id or "") if last else "",
            more=more,
            start=start,
            end=end or self.stamp(),
        )

    @api
    def timeline_lanes(
        self, scope: str | None, start: str, end: str, res: int | None
    ) -> dict[str, Any]:
        for value in (start, end):
            if value and not parse(value):
                raise bad(f"not a time: {value}")
        now = self.clock.now()
        high = parse(end) if end else now
        low = parse(start) if start else high - 86400
        if low >= high:
            raise bad("start must be before end")
        wanted = self._scope(scope)
        states, marks, before = [], [], {}
        for event in sorted(self.world.timeline, key=lambda e: e.ts):
            at = parse(event.ts)
            if at >= high or not wanted(event) or not event.ref:
                continue
            if event.kind != "agent.state" and at >= low:
                marks.append((at, event.ref, event.kind, event.id))
            if (to := word(event.kind, event.data.get("to"))) is None:
                continue
            if at >= low:
                states.append((at, event.ref, len(states), to))
            else:
                before[event.ref] = to
        records = {data.ref_of(r): r for r in self.world.records.values()}
        live = {ref: state.word(r) for ref, r in records.items() if r.state != "dead"}
        found = build(states, before, marks, start=low, end=high, now=now, res=res, live=live)
        for lane in found["lanes"]:
            lane["group"] = self.world.assign.get(lane["ref"])
            lane["gone"] = lane["ref"] not in records
        titled = self._titles(lane["ref"] for lane in found["lanes"])
        for lane in found["lanes"]:
            lane["title"] = titled.get(lane["ref"], "")
        found["kinds"] = glyphs()
        found["stale"] = []
        found["since"] = min(
            (parse(e.ts) for e in self.world.timeline if wanted(e) and e.ref), default=None
        )
        names = {g.id: g.name for g in self.world.groups.values()}
        found["lanes"].sort(
            key=lambda x: (
                x["gone"],
                x["group"] is None,
                names.get(x["group"], ""),
                min((s[0] for s in (*x["segs"], *x["marks"])), default=0),
                x["ref"],
            )
        )
        return found

    def _titles(self, refs: Iterable[str | None]) -> dict[str, str]:
        """The record's title, else the one written when the agent was removed."""
        wanted = {ref for ref in refs if ref}
        found = {
            e.ref: e.data["title"]
            for e in self.world.timeline
            if e.ref in wanted and e.data.get("title")
        }
        for rec in self.world.records.values():
            if (ref := data.ref_of(rec)) in wanted and (title := known_title(rec)):
                found[ref] = title
        return found

    def _scope(self, scope: str | None) -> Callable[[TimelineEvent], bool]:
        if not scope:
            return lambda e: True
        if scope.startswith("group:"):
            return lambda e: e.group == scope[6:]
        if scope.startswith("host:"):
            return lambda e: e.host == scope[5:]
        try:
            ref = data.ref_of(self.find(scope))
        except NotFound:  # a removed agent has its history still
            if not any(e.ref == scope for e in self.world.timeline):
                raise
            ref = scope
        return lambda e: e.ref == ref
