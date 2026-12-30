"""Questions to this machine's index: scopes, windows, cursors, pages and lanes.

An answer is never silently incomplete: the index is first read to the journal's end within a
budget, and when that was not reached this machine is named in `stale`.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from agentctl_core.agents import records
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.contrib import TimelineKind
from agentctl_core.kernel.errors import bad_request as _bad
from agentctl_core.model import ids
from agentctl_core.model.types import Page
from agentctl_core.timeline import retention
from agentctl_core.timeline.derive import DeriveCtx
from agentctl_core.timeline.index import Index
from agentctl_core.timeline.lanes import build
from agentctl_core.timeline.titles import named_refs, titles

MEMBERS_MAX = 1000
SPAN_MAX = 400 * 86400.0
Progress = Callable[[int, int], None]

# What plugins contributed to core.timeline_kinds; filled when the program has booted.
PLUGIN_KINDS: dict[str, TimelineKind] = {}


@dataclass(frozen=True)
class Scope:
    ref: str | None = None
    refs: tuple[str, ...] | None = None  # a group, already resolved by the asking side
    host: str | None = None


def parse_scope(
    text: str | None, *, members: Callable[[str], Sequence[str]] | None = None
) -> Scope:
    if not text:
        return Scope()
    if text.startswith("group:") and len(text) > 6 and members:
        refs = tuple(members(text[6:]))
        if len(refs) > MEMBERS_MAX:
            raise _bad(f"a group of more than {MEMBERS_MAX} agents has no timeline")
        return Scope(refs=refs)
    if text.startswith("host:") and ids.valid_host(text[5:]):
        return Scope(host=text[5:])
    host, sep, key = text.partition("/")
    if sep and ids.valid_host(host) and ids.valid_key(key):
        return Scope(ref=text)
    raise _bad("scope is host/key, group:<id> or host:<name>")


def _time(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = parse(text)
    if not (math.isfinite(value) and 0 < value < 1e11):
        raise _bad(f"not a time: {text[:40]}")
    return value


def parse_window(start: str | None, end: str | None, *, now: float) -> tuple[float, float]:
    """ISO-8601 or epoch seconds; the last day when nothing is said."""
    high = min(_time(end), now + 60) if end else now
    low = _time(start) if start else high - 86400
    if low >= high:
        raise _bad("the window must start before it ends")
    if high - low > SPAN_MAX:
        raise _bad("the window is longer than 400 days")
    return low, high


def encode_cursor(t: float, id: str) -> str:
    return f"{t:.6f}|{id}"


def decode_cursor(text: str) -> tuple[float, str] | None:
    if not text:
        return None
    stamp, sep, ident = text.partition("|")
    try:
        t = float(stamp)
    except ValueError:
        t = math.nan
    if not (sep and ident and math.isfinite(t)):
        raise _bad("not a cursor")
    return t, ident


def derive_ctx() -> DeriveCtx:
    return DeriveCtx(records.context().host, PLUGIN_KINDS)


def open_index() -> Index:
    """The index of this machine, journalled as config `timeline.wal` says."""
    ctx = records.context()
    wal = retention.settings(ctx.paths, ctx.config).get("wal")
    return Index(ctx.paths.state_dir / "index.db", wal=wal if isinstance(wal, bool) else None)


def _current(
    index: Index, answer: Callable[[], Any], budget_s: float, progress: Progress | None
) -> tuple[Any, list[str]]:
    """answer() from an index read to the journal's end; (answer, stale machines)."""
    journal_dir, ctx = records.context().paths.journal_dir, derive_ctx()
    for _ in range(2):
        resets = index.resets
        at_end = index.catch_up_to_end(journal_dir, ctx, budget_s=budget_s, progress=progress)
        found = answer()
        if index.resets == resets:
            return found, [] if at_end else [ctx.host]
    return found, [ctx.host]  # set aside twice while asked


def local_page(
    scope: Scope,
    window: tuple[float, float],
    kinds: Sequence[str] | None,
    limit: int = 200,
    cursor: str = "",
    *,
    budget_s: float = 2.0,
    progress: Progress | None = None,
) -> Page:
    """Newest first. Groups of the events are left to the asking side."""
    before = decode_cursor(cursor)
    index = open_index()
    start, end = window

    def answer() -> list:
        return index.events(
            start=start,
            end=end,
            ref=scope.ref,
            refs=scope.refs,
            host=scope.host,
            kinds=kinds,
            before=before,
            limit=limit + 1,
        )

    found, stale = _current(index, answer, budget_s, progress)
    named = titles(index, named_refs(found[:limit]))
    more = len(found) > limit
    found = found[:limit]
    return Page(
        tuple(found),
        cursor=encode_cursor(parse(found[-1].ts), found[-1].id) if more else "",
        more=more,
        start=iso(start),
        end=iso(end),
        stale=tuple(stale),
        titles=named,
    )


def local_lanes(
    scope: Scope,
    window: tuple[float, float],
    res: int | None = None,
    *,
    now: float,
    budget_s: float = 2.0,
    progress: Progress | None = None,
) -> dict[str, Any]:
    index = open_index()
    start, end = window
    which = {"ref": scope.ref, "refs": scope.refs, "host": scope.host}

    def answer() -> tuple:
        states, before = index.states(start=start, end=end, **which)
        marks = index.marks(start=start, end=end, **which)
        return states, before, marks, index.oldest(**which)

    (states, before, marks, since), stale = _current(index, answer, budget_s, progress)
    found = build(states, before, marks, start=start, end=end, now=now, res=res)
    found["stale"] = stale
    found["since"] = since
    named = titles(index, (lane["ref"] for lane in found["lanes"]))
    for lane in found["lanes"]:
        lane["title"] = named.get(lane["ref"], "")
    found["kinds"] = glyphs()
    return found


def glyphs() -> dict[str, str]:
    """The sign of each timeline kind that plugins contributed."""
    return {kind.type: kind.glyph for kind in PLUGIN_KINDS.values()}
