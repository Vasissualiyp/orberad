"""The state machine of an agent record. Pure functions: no files, no clock of its own."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields, replace
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.text import cap, one_line, visible
from agentctl_core.model.types import (
    ATTENTION_STATES,
    STATES,
    STORE_FIELDS,
    USER_FIELDS,
    Agent,
    Card,
    Patch,
    Permission,
    Usage,
)

# A patch changes the state through Patch.state only.
PROTECTED = frozenset(USER_FIELDS) | frozenset(STORE_FIELDS) | {"state"}
_KNOWN = frozenset(f.name for f in fields(Agent))
_TEXT_CAPS = {"attention": 500, "last_prompt": 500, "last_output": 800}
_TASK_CAP = 80
# Hook ordering: hooks run in the background, so a late one must not undo a newer one.
ENDED = "ended"  # in `extra`: "person" when a person ended the session in the harness
ORDER_KEY = "hook_order"  # in `extra`: [boot id, start time] of the hook that last set the state
ORDER_WINDOW_S = 60.0  # a hook older than that by more is from a restarted clock, not late
IDENTITY = frozenset({"session_id", "transcript_path", "model", "cwd"})
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})

# Ranking buckets by display word; a finished agent that was looked at sinks below idle ones.
_RANK = {
    "needs_permission": 0,
    "waiting_input": 1,
    "error": 2,
    "limited": 3,
    "done": 4,
    "background": 5,
    "working": 6,
    "idle": 7,
    "dead": 9,
}
_RANK_SEEN = 8


def mark_holds(rec: Agent) -> bool:
    """A mark stands while the agent is still in the state it was in when marked."""
    mark = rec.mark
    return mark is not None and mark.base_state == rec.state and mark.base_since == rec.state_since


# Words of agents that cannot be dismissed, and whose dismissal lapses.
ACTIVE = frozenset({"working", "waiting_input", "needs_permission", "background"})


def dismissed(rec: Agent) -> bool:
    """A dismissal holds while the agent stays in the state it was dismissed in."""
    return rec.dismissed_since == rec.state_since and word(rec) not in ACTIVE


def word(rec: Agent) -> str:
    if mark_holds(rec):
        return rec.mark.state
    if rec.state == "done":
        if rec.background:
            return "background"
        if rec.seen_at and parse(rec.seen_at) >= parse(rec.state_since):
            return "idle"
    return rec.state


def _shown(asked: Permission, old: Agent) -> Permission:
    """`asked` without secrets. Whole no longer when that hid something, or an option holds what
    is not seen; nor when another request waits already: the screen may still show that one."""
    safe = replace(asked, text=redact.text(asked.text), input=redact.text(asked.input))
    labels = [f"{option.label} {option.description}" for option in asked.options]
    before = old.permission if old.state == "needs_permission" else None
    whole = (
        safe == asked
        and all(redact.text(label) == label == visible(label) for label in labels)
        and (before is None or before.id == asked.id)
    )
    return safe if whole else replace(safe, whole=False)


def merge(old: Agent, changes: Mapping[str, Any]) -> Agent:
    """`old` with fields set and capped. Names that are not record fields go into `extra`."""
    known = {k: v for k, v in changes.items() if k in _KNOWN}
    unknown = {k: v for k, v in changes.items() if k not in _KNOWN}
    if unknown:
        known["extra"] = {**old.extra, **unknown}
    # Secrets never reach the record: what the agent asks is shown on every surface. Option labels
    # stay exact, as an answer is matched against them.
    if isinstance(known.get("attention"), str):
        known["attention"] = redact.text(known["attention"])
    if known.get("permission") is not None:
        known["permission"] = _shown(known["permission"], old)
    rec = replace(old, **known)
    capped: dict[str, Any] = {
        name: cap(getattr(rec, name), size)[0] for name, size in _TEXT_CAPS.items()
    }
    task = rec.task
    if not task and changes.get("last_prompt"):
        task = capped["last_prompt"]
    capped["task"] = one_line(task, _TASK_CAP)
    return replace(rec, **capped)


def advance(old: Agent, state: str, changes: Mapping[str, Any], *, now: str, source: str) -> Agent:
    """Set fields, move to `state` and apply what a transition implies."""
    if state not in STATES:
        raise ValueError(f"invalid state: {state!r}")
    rec = replace(merge(old, changes), state=state)
    if state != old.state:
        rec = _transition(old, rec, changes, now)
    if rec.mark is not None and not mark_holds(rec):
        rec = replace(rec, mark=None)
    return replace(rec, last_event_at=now, source=source)


def _transition(old: Agent, rec: Agent, changes: Mapping[str, Any], now: str) -> Agent:
    state = rec.state
    updates: dict[str, Any] = {
        "state_since": now,
        "summary": "",
        "startup_idle": bool(changes.get("startup_idle", False)),
    }
    if old.state == "working":
        updates["usage"] = _count(old, now)
    if state not in ATTENTION_STATES:
        updates["attention"] = ""
    if state != "waiting_input":
        updates["question"] = None
    if state != "needs_permission":
        updates["permission"] = None
    if state != "limited":
        updates["limit"] = None
    if state != "error":
        updates["error_kind"] = None
    if state != "done":
        updates["background"] = ""
    return replace(rec, **updates)


def _count(old: Agent, now: str) -> Usage:
    began = parse(old.state_since)
    spent = max(0.0, parse(now) - began) if began else 0.0
    return Usage(round(old.usage.working_s + spent, 3), old.usage.turns + 1)


def apply(old: Agent | None, patch: Patch, *, now: str, source: str) -> Agent | None:
    """What a harness patch makes of a record; None when nothing is to be written."""
    if old is None:
        return None
    # A late hook after a kill must not bring the agent back; how a session ended still counts.
    if old.state == "dead" and not patch.reviving:
        if patch.state != "dead" or ENDED not in patch.fields:
            return None
        patch = replace(patch, fields={ENDED: patch.fields[ENDED]})
    patch = _in_order(old, patch)
    if patch is None or (patch.skip_if_working and old.state == "working"):
        return None
    changes = {k: v for k, v in patch.fields.items() if k not in PROTECTED}
    if patch.order is not None and patch.state is not None:
        changes[ORDER_KEY] = list(patch.order)
    state = old.state if patch.state is None else patch.state
    return advance(old, state, changes, now=now, source=source)


def _in_order(old: Agent, patch: Patch) -> Patch | None:
    """What a hook may still change when a newer hook set the state: identity fields only."""
    last = old.extra.get(ORDER_KEY)
    if patch.order is None or not isinstance(last, (list, tuple)) or len(last) != 2:
        return patch
    boot, at = patch.order
    if last[0] != boot or not isinstance(last[1], (int, float)) or at < last[1] - ORDER_WINDOW_S:
        return patch  # another boot, or a clock that started again
    tool = patch.skip_if_working or patch.event in TOOL_EVENTS
    tied = at == last[1] and patch.state == "working" and tool
    if at >= last[1] and not (tied and old.state in ("done", "idle", "dead")):
        return patch
    kept = {k: v for k, v in patch.fields.items() if k in IDENTITY}
    return replace(patch, state=None, fields=kept, reviving=False) if kept else None


def rank_key(card: Card) -> tuple:
    """Pinned first, then by urgency, then the most recently active."""
    bucket = _RANK.get(card.word, _RANK["dead"])
    seen_done = (card.word == "done" and not card.unseen) or (
        card.word == "idle" and card.state == "done"
    )
    if seen_done:
        bucket = _RANK_SEEN
    return (not card.pinned, bucket, -parse(card.last_event_at), card.ref)
