"""Which changes of the fleet, and which events, are worth a note. Pure but for the note's id."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.text import one_line
from agentctl_core.model.types import Card
from agentctl_core.notify import kinds

Note = dict[str, Any]

MAX_AGE_S = 600.0  # an older state never notifies: a reconnecting host must not replay history
NEW_CARD_AGE_S = 60.0  # the same for a card not seen before
TITLE_MAX, TEXT_MAX, DETAIL_MAX, NAME_MAX, URL_MAX = 120, 160, 100, 40, 500
AGENTS_URL = "/app/agents"
NEEDS_YOU = frozenset({"needs_permission", "waiting_input"})


def notes_from(prev: Mapping[str, Card] | None, cards: Sequence[Card], now: float) -> list[Note]:
    """Notes for the cards that entered, or entered again, a raising word since `prev`.

    `prev` is None for the first snapshot of a process, which raises nothing."""
    if prev is None:
        return []
    waiting = needs_you(cards)
    return [_agent_note(c, waiting, now) for c in cards if _raises(prev.get(c.ref), c, now)]


def needs_you(cards: Sequence[Card]) -> int:
    return sum(1 for c in cards if c.word in NEEDS_YOU and not (_child(c) or c.host_stale))


def _child(card: Card) -> bool:
    return card.sub or card.parent is not None or not card.main


def _raises(old: Card | None, card: Card, now: float) -> bool:
    if card.word not in kinds.RAISING or _child(card) or card.host_stale or card.mark:
        return False
    since = parse(card.state_since)
    age = now - since
    if age > MAX_AGE_S:
        return False
    if old is None:
        return age <= NEW_CARD_AGE_S
    return old.word != card.word or since > parse(old.state_since)


def _agent_note(card: Card, waiting: int, now: float) -> Note:
    kind = kinds.RAISING[card.word]
    if kind == "done" and card.handoff_from:
        kind = "handoff"
    place = _place(card)
    note = _note(kind, f"{card.name or card.sid} {kinds.PHRASES[kind]}", place, now)
    note.update(
        ref=card.ref,
        url=_agent_url(card.ref),
        tag=_tag("a", card.ref),
        since=card.state_since,
        place=place,
        count=waiting,
    )
    detail = _detail(card, kind)
    if detail:
        note["detail"] = detail
    return note


def _detail(card: Card, kind: str) -> str:
    """The agent's own words, redacted and cut; sent only to devices that ask for them."""
    text = ""
    if kind == "permission" and card.permission:
        text = card.permission.text
    elif kind == "question" and card.question and card.question.parts:
        text = card.question.parts[0].text
    return _clean(text, DETAIL_MAX)


def _clean(text: Any, limit: int) -> str:
    return one_line(redact.text(str(text or "")), limit)


def _place(card: Card) -> str:
    parts = [p for p in card.cwd.split("/") if p]
    return "/".join(parts[-2:]) if parts else card.place


def _agent_url(ref: str) -> str:
    return AGENTS_URL + "/" + "/".join(quote(p, safe="") for p in ref.split("/"))


def _tag(prefix: str, value: str) -> str:
    return f"{prefix}-{hashlib.sha256(value.encode()).hexdigest()[:16]}"


def _note(kind: str, title: str, text: str, now: float) -> Note:
    return {
        "id": "n-" + secrets.token_hex(6),
        "kind": kind,
        "title": one_line(title, TITLE_MAX),
        "text": one_line(text, TEXT_MAX),
        "url": AGENTS_URL,
        "tag": _tag("k", kind),
        "ts": iso(now),
        "count": 0,
    }


def device_note(data: Mapping[str, Any], now: float) -> Note:
    """From the data of `device.added`; `exclude` names the new device, which hears nothing."""
    name = _clean(data.get("name"), NAME_MAX)
    text = f"{name} ({data.get('role', '')}, {data.get('method', '')})"
    note = _note("device", "New device paired", text, now)
    note.update(url="/app/settings", tag="device", exclude=str(data.get("id", "")))
    return note


def chat_note(title: str, text: str, about: str, now: float) -> Note:
    """What happened to a linked chat (`about`: its device id or channel), for the owner."""
    note = _note("device", title, _clean(text, TEXT_MAX), now)
    note.update(url="/app/settings", tag=_tag("c", about))
    return note


def request_note(data: Mapping[str, Any], now: float) -> Note:
    """From `notify.request` data or a call of the notify service; raises ValueError without a
    kind and a title. A url outside the app and a ref that is not host/key are dropped."""
    kind, title = data.get("kind"), _clean(data.get("title"), TITLE_MAX)
    if not isinstance(kind, str) or not kind or not title:
        raise ValueError("a note needs a kind and a title")
    note = _note(kind, title, _clean(data.get("text"), TEXT_MAX), now)
    ref = data.get("ref")
    if isinstance(ref, str) and len(parts := ref.split("/")) == 2 and all(parts):
        note.update(ref=ref, url=_agent_url(ref), tag=_tag("a", ref))
    url = data.get("url")
    if isinstance(url, str) and url.startswith("/app/") and len(url) <= URL_MAX:
        note["url"] = url
    return note
