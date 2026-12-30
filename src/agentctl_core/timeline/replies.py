"""What other machines answer to node op `journal`, checked item by item, and their lanes put
together with this machine's: data from another machine, so nothing in it is trusted."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from agentctl_core.kernel.clock import parse
from agentctl_core.model.codec import from_dict
from agentctl_core.model.types import TimelineEvent


def number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("not a number")
    return value


TITLE_MAX = 120


def titles(found: Any) -> dict[str, str]:
    if not isinstance(found, Mapping):
        return {}
    return {str(k): v[:TITLE_MAX] for k, v in found.items() if isinstance(v, str) and v}


def events(
    reply: Mapping[str, Any], limit: int
) -> tuple[list[TimelineEvent], bool, dict[str, str]]:
    """What a node answered; it is data from another machine, so bad items are left out."""
    if not isinstance(items := reply.get("events"), list):
        raise ValueError("an answer without events")
    found = []
    for item in items[:limit]:
        try:
            json.dumps(item, ensure_ascii=False, allow_nan=False).encode()
            event = from_dict(TimelineEvent, item)
        except (ValueError, TypeError, RecursionError):
            continue
        if parse(event.ts):
            found.append(replace(event, group=None))
    return found, reply.get("more") is True, titles(reply.get("titles"))


def lanes_of(reply: Mapping[str, Any]) -> dict[str, Any]:
    """A node's lanes, checked: anything malformed makes the whole answer unusable."""
    found = []
    for lane in reply["lanes"]:
        segs = [[number(a), number(b), str(word)] for a, b, word in lane["segs"]]
        marks = [
            [number(at), str(kind), int(number(count)), str(first)]
            for at, kind, count, first in lane["marks"]
        ]
        ref, host = str(lane["ref"]), str(lane["host"])
        title = str(lane.get("title") or "")[:TITLE_MAX]
        found.append({"ref": ref, "host": host, "title": title, "segs": segs, "marks": marks})
    kinds = reply.get("kinds")
    return {
        "mark_res": int(number(reply.get("mark_res", reply["res"]))),
        "kinds": {str(k): str(v)[:4] for k, v in kinds.items()}
        if isinstance(kinds, Mapping)
        else {},
        "start": number(reply["start"]),
        "res": int(number(reply["res"])),
        "truncated": reply.get("truncated") is True,
        "since": number(reply["since"]) if reply.get("since") is not None else None,
        "lanes": found,
    }


def _tidy(value: float) -> float:
    return int(value) if value == int(value) else round(value, 3)


def clip(answer: Mapping[str, Any], start: float, end: float) -> list[dict[str, Any]]:
    """The lanes of an answer, with offsets counted from `start` and cut to the window."""
    shift, span = answer["start"] - start, end - start
    if not shift:
        return [dict(lane) for lane in answer["lanes"]]
    kept = []
    for lane in answer["lanes"]:
        segs = []
        for offset, duration, word in lane["segs"]:
            low, high = max(offset + shift, 0), min(offset + shift + duration, span)
            if high > low:
                segs.append([_tidy(low), _tidy(high - low), word])
        marks = [
            [_tidy(at + shift), *rest] for at, *rest in lane["marks"] if 0 <= at + shift < span
        ]
        if segs or marks:
            kept.append({**lane, "segs": segs, "marks": marks})
    return kept


def merged(lanes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One lane per agent: another machine may hold markers of it too."""
    by_ref: dict[str, dict[str, Any]] = {}
    for lane in lanes:
        held = by_ref.get(lane["ref"])
        if held is None:
            by_ref[lane["ref"]] = dict(lane)
            continue
        # the machine of the agent has its states, and its record
        best, other = (lane, held) if len(lane["segs"]) > len(held["segs"]) else (held, lane)
        marks = sorted([*held["marks"], *lane["marks"]])
        title = best.get("title") or other.get("title") or ""
        by_ref[lane["ref"]] = {**best, "title": title, "marks": marks}
    return list(by_ref.values())
