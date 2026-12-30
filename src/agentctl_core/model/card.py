"""Cards: what lists, graphs and chats show of a record."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.text import one_line
from agentctl_core.model import ids, stamp, state
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Agent, Card

TITLE_MAX = 48
_REF = re.compile(r"@[a-z]+:\S+\s*")
_LEAD = re.compile(r"^(?:#{1,6}|>|[-*+]|\d+[.)])\s+")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MARK = re.compile(r"`+|\*\*|__|(?<!\w)[*_]+|[*_]+(?!\w)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
# A record from another machine has that machine's home directory, not ours.
_ANY_HOME = re.compile(r"(?:/home|/Users)/[^/]+")
_WORKTREE_DIRS = {"worktrees", ".worktrees"}


def place(cwd: str, home: str | None = None) -> str:
    """Where an agent runs: the last directory, home as ~, worktrees as repo/wt:name."""
    path = cwd.rstrip("/")
    if not path:
        return "/" if cwd else ""
    home = (os.environ.get("HOME", "") if home is None else home).rstrip("/")
    other = _ANY_HOME.match(path)
    for prefix in (home, other.group(0) if other else ""):
        if prefix and (path == prefix or path.startswith(prefix + "/")):
            path = "~" + path[len(prefix) :]
            break
    parts = [part for part in path.split("/") if part]
    for i in range(1, len(parts) - 1):
        if parts[i] in _WORKTREE_DIRS:
            return f"{parts[i - 1]}/wt:{parts[i + 1]}"
    return parts[-1] if parts else "/"


def short_title(task: str) -> str:
    """A title made from the first prompt: its first sentence without reference tokens, markdown
    marks or a leading path, cut at a word near 48 characters."""
    task = stamp.text_of(task)
    text = " ".join(task.split())
    while _REF.match(text):
        text = _REF.sub("", text, count=1)
    while _LEAD.match(text):
        text = _LEAD.sub("", text, count=1)
    text = _MARK.sub("", _LINK.sub(r"\1", text)).strip()
    first, _, rest = text.partition(" ")
    if "/" in first and "://" not in first:
        text = rest.strip() or first.rstrip("/:").rpartition("/")[2]
    sentence = _SENTENCE.split(text, maxsplit=1)[0]
    if len(sentence) >= 8:
        text = sentence[:-1] if sentence.endswith(".") else sentence
    if not text:
        return one_line(task, TITLE_MAX)
    if len(text) > TITLE_MAX:
        cut = text.rfind(" ", 0, TITLE_MAX)
        text = text[: cut if cut >= TITLE_MAX // 2 else TITLE_MAX - 1].rstrip(" ,;:-") + "…"
    return text


def known_title(rec: Agent) -> str:
    """What an agent was called, for what outlives its card: the name it was given, else the
    title of its card; "" when nothing says."""
    return rec.name or one_line(rec.label or rec.summary, 120) or short_title(rec.task)


def card_of(
    rec: Agent, *, host_stale: bool = False, extra_x: Mapping[str, Any] | None = None
) -> Card:
    holds = state.mark_holds(rec)
    seen = bool(rec.seen_at) and parse(rec.seen_at) >= parse(rec.state_since)
    permission = rec.permission
    if permission is not None:
        # cards go to every page and stream: the tool input does not
        permission = replace(permission, expect_since=rec.state_since, input="", whole=False)
    return Card(
        ref=ids.ref(rec.host, rec.key),
        host=rec.host,
        key=rec.key,
        sid=ids.sid(rec.host, rec.key),
        kind=rec.kind,
        state=rec.state,
        word=state.word(rec),
        state_since=rec.state_since,
        title=one_line(rec.label or rec.summary, 120) or short_title(rec.task),
        attention=one_line(rec.attention, 160),
        task=one_line(rec.task, 80),
        place=place(rec.cwd),
        cwd=rec.cwd,
        branch=rec.branch,
        model=rec.model,
        name=rec.name,
        main=rec.parent is None,
        parent=None if rec.parent is None else ids.ref(rec.host, rec.parent),
        sub=rec.parent is not None,
        host_stale=host_stale,
        pinned=rec.pinned,
        label=rec.label,
        mark=rec.mark.state if holds else None,
        unseen=rec.state == "done" and not holds and not seen,
        origin=rec.origin,
        refs=dict(rec.refs),
        question=rec.question,
        permission=permission,
        limit=rec.limit,
        background=rec.background,
        started_at=rec.started_at,
        last_event_at=rec.last_event_at,
        spawned_by=rec.spawned_by,
        started_by=rec.started_by,
        handoff_from=None if rec.handoff_from is None else dict(rec.handoff_from),
        handoff_to=tuple(dict(entry) for entry in rec.handoff_to),
        dismissed=state.dismissed(rec),
        resumable=rec.state == "dead" and bool(rec.session_id) and rec.parent is None,
        x={**rec.x, **(extra_x or {})},
    )


def record_view(rec: Agent) -> dict[str, Any]:
    """The record as a page or a stream may show it: without the tool input of a permission."""
    if rec.permission is not None:
        rec = replace(rec, permission=replace(rec.permission, input="", whole=False))
    return to_dict(rec)


def rank(cards: Iterable[Card]) -> list[Card]:
    return sorted(cards, key=state.rank_key)
