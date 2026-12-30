"""Node op `journal`: this machine's history for another one. Only derived events leave it."""

from __future__ import annotations

import importlib
import math
from typing import Any

from agentctl_core.agents import records
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids
from agentctl_core.model.codec import to_dict

BUDGET_S = 5.0  # for the index to reach the journal's end
REFS_MAX = 1000
LIMIT_MAX = 2000
SPAN_MAX = 400 * 86400 + 120


def _check(ok: object, what: str) -> None:
    if not ok:
        raise Refused("bad_request", f"journal: bad {what}")


def _ref(value: object) -> bool:
    if not isinstance(value, str):
        return False
    host, slash, key = value.partition("/")
    return bool(slash) and ids.valid_host(host) and ids.valid_key(key)


def _time(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0 <= value < 1e11
    )


def _whole(value: object, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= high


def _texts(value: object, count: int, length: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= count
        and all(isinstance(item, str) and 0 < len(item) <= length for item in value)
    )


def handle(payload: dict[str, Any]) -> dict[str, Any]:
    what, start, end = (payload.get(name) for name in ("what", "start", "end"))
    _check(what in ("page", "lanes"), "what")
    _check(_time(start) and _time(end) and 0 < end - start <= SPAN_MAX, "window")
    ref, refs, host = (payload.get(name) for name in ("ref", "refs", "host"))
    _check(ref is None or _ref(ref), "ref")
    _check(refs is None or (_texts(refs, REFS_MAX, 200) and all(map(_ref, refs))), "refs")
    _check(host is None or (isinstance(host, str) and ids.valid_host(host)), "host")
    kinds, cursor = payload.get("kinds"), payload.get("cursor", "")
    _check(kinds is None or _texts(kinds, 100, 80), "kinds")
    _check(isinstance(cursor, str) and len(cursor) <= 200, "cursor")
    limit, res = payload.get("limit", 200), payload.get("res")
    _check(_whole(limit, LIMIT_MAX), "limit")
    _check(res is None or _whole(res, 86400), "res")

    query = importlib.import_module("agentctl_core.timeline.query")
    scope = query.Scope(ref=ref, refs=None if refs is None else tuple(refs), host=host)
    nothing = refs is not None and not refs
    if what == "page":
        if nothing:
            return {"events": [], "more": False, "cursor": "", "titles": {}, "behind": False}
        page = query.local_page(
            scope, (start, end), kinds or None, limit, cursor, budget_s=BUDGET_S
        )
        return {
            "events": to_dict(page.events),
            "more": page.more,
            "cursor": page.cursor,
            "titles": page.titles,
            "behind": bool(page.stale),
        }
    now = records.context().clock.now()
    if nothing:
        step = importlib.import_module("agentctl_core.timeline.lanes").pick_res(end - start, res)
        empty = {"start": start, "end": end, "res": step, "mark_res": step, "truncated": False}
        return empty | {"kinds": {}, "stale": [], "lanes": [], "behind": False}
    found = query.local_lanes(scope, (start, end), res, now=now, budget_s=BUDGET_S)
    return to_dict(found) | {"stale": [], "behind": bool(found["stale"])}
