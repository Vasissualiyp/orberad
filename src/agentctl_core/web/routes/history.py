"""The timeline."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agentctl_core.kernel.clock import parse
from agentctl_core.timeline.lanes import RES_STEPS
from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import bad, number

TURN_PAGES = 10  # how far back a time is looked for
TURN_PAGE = 100
EXACT_S = 2.0


def get(req: Request) -> Response:
    kinds = [k for value in req.query.get("kinds", ()) for k in value.split(",") if k]
    cursor = req.arg("cursor", "")
    page = req.app.backend.timeline(
        req.arg("scope") or None,
        req.arg("start", ""),
        req.arg("end", ""),
        kinds or None,
        number(req, "limit", 200, 1, 2000),
        **({"cursor": cursor} if cursor else {}),
    )
    return Response.json(page)


def lanes(req: Request) -> Response:
    res = None
    if text := req.arg("res", ""):
        if text not in {str(step) for step in RES_STEPS}:
            raise bad(f"res is one of {', '.join(map(str, RES_STEPS))}")
        res = int(text)
    found = req.app.backend.timeline_lanes(
        req.arg("scope") or None, req.arg("start", ""), req.arg("end", ""), res
    )
    return Response.json(found)


def turn(req: Request) -> Response:
    """The newest turn of an agent's conversation that is not later than `ts`; its first turn when
    `ts` is earlier and the conversation is held from its beginning."""
    ref, ts = req.arg("ref"), req.arg("ts", "")
    if not ref:
        raise bad("ref is missing")
    if not (asked := parse(ts)):
        raise bad("ts is an ISO-8601 time")
    found = _turn_before(req.app.backend, ref, asked)
    if found is None:
        return Response.json({"turn": None, "exact": False})
    return Response.json({"turn": found[1], "exact": abs(asked - found[0]) <= EXACT_S})


def _turn_before(backend: Any, ref: str, asked: float) -> tuple[float, str] | None:
    before = None
    for _ in range(TURN_PAGES):
        page = backend.transcript(ref, before=before, limit=TURN_PAGE)
        turns: Sequence[Any] = page.turns
        # turns are in order: the newest page that reaches back far enough holds the answer
        early = [(at, t.id) for t in turns if (at := parse(t.ts)) and at <= asked]
        if early:
            return max(early, key=lambda pair: pair[0])
        # earlier than the first turn of a conversation held from its beginning: that first turn
        if turns and not page.truncated_before and not page.partial:
            return parse(turns[0].ts) or asked, turns[0].id
        if not page.truncated_before or not page.first or page.first == before:
            break
        before = page.first
    return None
