"""What the web page does to an agent of another machine: the acts of `AgentsBackend.act`,
sent through `hosts.route`, and the stream's poll of its conversation, which asks the other
machine only when there may be news (the cost is in the contract, 11.4)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from agentctl_core.agents import rails, records
from agentctl_core.hosts import fleet as hosts_fleet
from agentctl_core.hosts import route, webops
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids
from agentctl_core.model import types as t

REMOTE_TURNS_S = 3.0  # a working remote agent's transcript is asked again at most this often
MARKS_MAX = 200  # remote conversations whose last ask is remembered
FINISHED = ("done", "idle", "dead")  # words whose agents may be closed without a confirmation
WEB = t.Actor("web")  # who reads for a page


def act(
    card: Callable[[t.Agent], t.Card],
    rec: t.Agent,
    action: str,
    args: Mapping[str, Any],
    actor: t.Actor,
    *,
    typed: str | None = None,
) -> tuple[dict[str, Any], t.Agent]:
    """`AgentsBackend.act` for an agent of another machine, which applies the rails itself;
    `card` makes the cards of the answer. Also returns the record the act left."""
    full, expect = ids.ref(rec.host, rec.key), args.get("expect_since")
    extra: dict[str, Any] = {}
    if action == "send":
        if not isinstance(text := args.get("text"), str):
            raise Refused("bad_request", "text must be a text")
        attachments = args.get("attachments") or None
        sent = {"expect_since": expect, "attachments": attachments}
        if typed is not None:
            sent["typed"] = typed
        after = route.send(full, text, actor=actor, **sent)
        extra = {"sent": True}
    elif action == "kill":
        after, extra = _kill(card, full, args, actor), {"killed": True}
    elif action == "seen":
        if expect is not None and expect != rec.state_since:
            why = "the agent has moved on"
            return {"seen": False, "why": why, "card": card(rec)}, rec
        after = route.set_user_fields(full, {"seen_at": True}, actor=actor)
        extra = {"seen": True}
    elif action in ("mark", "pin", "label", "name"):
        field, key = {"mark": ("mark", "state"), "pin": ("pinned", "pinned")}.get(
            action, (action, action)
        )
        if key not in args:
            raise Refused("bad_request", f"{key} is missing")
        after = route.set_user_fields(full, {field: args[key]}, actor=actor)
    elif action in ("dismiss", "undismiss"):
        rails.check(actor, "dismiss", rec, expect)
        value = True if action == "dismiss" else None
        after = route.set_user_fields(full, {"dismissed": value}, actor=actor)
    elif action == "answer":
        after, extra = _answer(full, args, actor), {"answered": True}
    elif action == "model":
        if not isinstance(model := args.get("model"), str) or not model:
            raise Refused("bad_request", "model is missing")
        rails.check(actor, "model", rec, expect)
        after = route.set_model(full, model, actor=actor)
    elif action == "continue":
        after = route.continue_one(full, actor=actor)
    else:
        raise Refused("bad_request", f"unknown action {action!r}")
    return {**extra, "card": card(after)}, after


def _kill(
    card_of: Callable[[t.Agent], t.Card], full: str, args: Mapping[str, Any], actor: t.Actor
) -> t.Agent:
    expect = args.get("expect_since")
    # the confirmation depends on what the agent does now, not on a minute ago
    rec = route.resolve(full, max_age=hosts_fleet.FRESH_S)
    card = card_of(rec)
    current = expect is None or expect == rec.state_since  # a stale look is told first
    named = args.get("confirm_sid")
    if current and named != card.sid and (named is not None or card.word not in FINISHED):
        raise Refused("confirm_required", f"confirm by naming the agent: {card.sid}")
    return route.kill(full, actor=actor, expect_since=expect)


def _answer(full: str, args: Mapping[str, Any], actor: t.Actor) -> t.Agent:
    expect, parts = args.get("expect_since"), args.get("parts") or ()
    if not isinstance(expect, str) or not isinstance(parts, (list, tuple)):
        raise Refused("bad_request", "expect_since or parts is missing or wrong")
    choice = None if args.get("choice") is None else str(args["choice"])
    answer = t.Answer(choice=choice, label=str(args.get("label") or ""), parts=tuple(parts))
    return route.answer(full, answer, actor=actor, expect_since=expect)


def whole(chunks: Iterator[bytes], length: int) -> bytes:
    """A file for another machine, which travels in one call."""
    if length > webops.REMOTE_UPLOAD_MAX:
        raise Refused("bad_request", webops.UPLOAD_TOO_BIG)
    data = bytearray()
    for chunk in chunks:
        data += chunk
        if len(data) > webops.REMOTE_UPLOAD_MAX:
            raise Refused("bad_request", webops.UPLOAD_TOO_BIG)
    if len(data) != length:  # the other machine cannot tell that a part is missing
        raise Refused("bad_request", "the upload was cut short")
    return bytes(data)


class Turns:
    """The last ask of each watched remote conversation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # ref -> (record rev or None after a failure, when asked, cursors that are up to date)
        self._marks: dict[str, tuple[int | None, float, tuple[str, ...]]] = {}

    def poll(self, rec: t.Agent, full: str, since: str, where: Mapping[str, Any]) -> t.TurnPage:
        """A stream's poll of a remote conversation: asked only when there may be news."""
        nothing = t.TurnPage((), cursor=since, kind=rec.kind, key=rec.key)
        now = records.context().clock.monotonic()
        rev, asked, cursors = self._marks.get(full, (None, -REMOTE_TURNS_S, ()))
        lately = now - asked < REMOTE_TURNS_S
        if rev is None and lately:  # it did not answer a moment ago
            return nothing
        if rev == rec.rev and since in cursors and (rec.state != "working" or lately):
            return nothing
        try:
            page = route.transcript(full, actor=WEB, **where)
        except Refused as error:
            if error.code != "host_down":
                self._keep(full, (rec.rev, now, (since,)))
                raise
            self._keep(full, (None, now, ()))
            return nothing  # the fleet says that the machine is down
        # with more to come, the cursor just given is not up to date yet
        self._keep(full, (rec.rev, now, (since,) if page.more else (since, page.cursor)))
        return page

    def _keep(self, full: str, mark: tuple[int | None, float, tuple[str, ...]]) -> None:
        with self._lock:
            self._marks.pop(full, None)
            self._marks[full] = mark
            while len(self._marks) > MARKS_MAX:
                del self._marks[next(iter(self._marks))]
