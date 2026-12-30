"""Per-agent lanes of state segments and markers, bucketed so that any window stays small. Pure."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

RES_STEPS = (10, 60, 300, 900, 3600, 10800, 21600, 86400)  # seconds
MAX_BUCKETS = 1500
MAX_MARKS = 4000
PRIORITY = (
    "needs_permission",
    "waiting_input",
    "error",
    "limited",
    "working",
    "background",
    "done",
    "idle",
    "dead",
)
_RANK = {word: rank for rank, word in enumerate(PRIORITY)}
# The events that set an agent's state on its lane.
STATE_KINDS = ("agent.state", "agent.started", "agent.removed", "agent.deleted")
FIRST = "idle"  # the state of a start whose journal line does not say it
# Which kind stands for a place that holds several, the most telling first; "x." a plugin's.
_TELLING = (
    "agent.removed", "agent.deleted", "agent.started", "agent.handoff", "agent.duplicated",
    "agent.revived", "agent.continued", "agent.sent", "agent.answered", "agent.message", "x.",
    "agent.published", "agent.uploaded", "agent.model", "agent.renamed",
)  # fmt: skip


def word(kind: str, to: str | None) -> str | None:
    """The state an event of STATE_KINDS gives its agent: a start the state it began in, a
    removal or deletion `dead`, so that no segment stays open; None for other kinds."""
    if kind == "agent.state":
        return to
    if kind == "agent.started":
        return to or FIRST
    return "dead" if kind in STATE_KINDS else None


# (from, to, word) of one ref, times in seconds from the start of the window, oldest first
_Span = tuple[float, float, str]
# (ref, bucket offset, kind) -> [count, first id]
_Marks = dict[tuple[str, int, str], list[Any]]


def pick_res(span: float, asked: int | None = None) -> int:
    """The smallest step, at least `asked`, that gives at most MAX_BUCKETS buckets."""
    for step in RES_STEPS:
        if step >= (asked or 0) and span / step <= MAX_BUCKETS:
            return step
    return RES_STEPS[-1]


def _spans(
    states: Sequence[tuple[float, str, str, str]],
    before: Mapping[str, str],
    start: float,
    limit: float,
) -> dict[str, list[_Span]]:
    """The unbucketed segments of each ref, oldest first; `dead` ends a lane until the agent is
    seen in another state. `states` are in time order for each ref; of the states of one moment
    the last written (highest `seq`) holds, the others only mark their bucket."""
    held: dict[str, tuple[float, str, Any]] = {ref: (0.0, w, None) for ref, w in before.items()}
    out: dict[str, list[_Span]] = {}
    for t, ref, seq, word in states:
        at = t - start
        at = 0.0 if at < 0 else limit if at > limit else at
        last = held.get(ref)
        if last and at == last[0] and last[2] is not None and seq < last[2]:
            if at < limit:  # written before the state that holds
                out.setdefault(ref, []).append((at, at, word))
            continue
        if last and last[1] != "dead" and last[0] < limit:
            out.setdefault(ref, []).append((last[0], at, last[1]))
        held[ref] = (at, word, seq)
    for ref, (since, word, _seq) in held.items():
        if word != "dead" and since < limit:
            out.setdefault(ref, []).append((since, limit, word))
    return out


def _segments(spans: Mapping[str, Sequence[_Span]], res: int, limit: int) -> dict[str, list]:
    """[offset, duration, word] per ref; a bucket with several words shows the most urgent.
    The spans of a ref are in time order, so its buckets come in order too."""
    ranks = dict(_RANK)  # words as numbers, the most urgent lowest; unknown words come last
    out: dict[str, list[list[Any]]] = {}
    for ref, mine in spans.items():
        numbers: list[int] = []
        best: list[int] = []
        cur, low = -1, 0  # the bucket being filled and its most urgent rank
        for since, until, word in mine:
            rank = ranks.get(word)
            if rank is None:
                rank = ranks[word] = len(ranks)
            first = int(since // res)
            # A state that lasted no time still marks its bucket.
            stop = max(first + 1, math.ceil(until / res))
            if first == cur:
                low = min(low, rank)
                if stop == first + 1:
                    continue
                first += 1
            if cur >= 0:
                numbers.append(cur)
                best.append(low)
            if stop - 1 > first:  # the buckets it fills
                numbers.extend(range(first, stop - 1))
                best.extend([rank] * (stop - 1 - first))
            cur, low = stop - 1, rank
        if cur >= 0:
            numbers.append(cur)
            best.append(low)
        out[ref] = _joined(numbers, best, list(ranks), res, limit)
    return out


def _joined(numbers: list[int], best: list[int], words: list[str], res: int, limit: int) -> list:
    segs: list[list[Any]] = []
    for number, rank in zip(numbers, best, strict=True):
        offset, until = number * res, min((number + 1) * res, limit)
        if until <= offset:
            continue
        word = words[rank]
        last = segs[-1] if segs else None
        if last and last[2] == word and last[0] + last[1] == offset:
            last[1] = until - last[0]
        else:
            segs.append([offset, until - offset, word])
    return segs


def _collapsed(marks: Sequence[tuple[float, str, str, str]], res: int) -> _Marks:
    """`marks` are (offset, ref, kind, id), oldest first."""
    out: _Marks = {}
    for at, ref, kind, ident in marks:
        entry = out.setdefault((ref, int(at // res) * res, kind), [0, ident])
        entry[0] += 1
    return out


def _coarser(marks: _Marks, res: int) -> _Marks:
    """The same marks in wider buckets; every step is a multiple of the one before."""
    out: _Marks = {}
    for (ref, offset, kind), (count, ident) in marks.items():
        entry = out.setdefault((ref, offset // res * res, kind), [0, ident])
        entry[0] += count
    return out


def _one_kind(marks: _Marks) -> _Marks:
    """One mark for a lane's bucket: of the kind that tells most, with the count of all."""

    def rank(kind: str) -> int:
        kind = "x." if kind.startswith("x.") else kind
        return _TELLING.index(kind) if kind in _TELLING else len(_TELLING)

    best: dict[tuple[str, int], tuple[str, list[Any]]] = {}
    for (ref, offset, kind), (count, ident) in marks.items():
        found = best.get((ref, offset))
        if found is None:
            best[ref, offset] = (kind, [count, ident])
        elif rank(kind) < rank(found[0]):
            best[ref, offset] = (kind, [found[1][0] + count, ident])
        else:
            found[1][0] += count
    return {(ref, offset, kind): entry for (ref, offset), (kind, entry) in best.items()}


def build(
    states: Sequence[tuple[float, str, str, str]],
    before: Mapping[str, str],
    marks: Sequence[tuple[float, str, str, str]],
    *,
    start: float,
    end: float,
    now: float,
    res: int | None = None,
    live: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The lanes object. `states` are (t, ref, seq, word), `seq` the write order of the states of
    one moment, in time order for each ref; `before` the state of each ref at
    `start`, `marks` (t, ref, kind, id). Refs without a state have no lane. An open segment runs
    to now for every ref not dead, so the `live` states add nothing to that."""
    limit = max(min(end, now) - start, 0.0)
    spans = _spans(states, before, start, limit)
    known = spans.keys()
    inside = sorted(
        ((t - start, ref, kind, ident) for t, ref, kind, ident in marks
         if start <= t < end and ref in known),
        key=lambda mark: mark[0],
    )  # fmt: skip
    step = pick_res(end - start, res)
    # The cap is on the markers alone: they go into wider buckets until they fit, while the
    # segments keep the step that was asked for.
    mark_step = step
    collapsed = _collapsed(inside, mark_step)
    while len(collapsed) > MAX_MARKS and mark_step != RES_STEPS[-1]:
        mark_step = RES_STEPS[RES_STEPS.index(mark_step) + 1]
        collapsed = _coarser(collapsed, mark_step)
    if len(collapsed) > MAX_MARKS:  # rather than leave the oldest out
        collapsed = _one_kind(collapsed)
    keys = sorted(collapsed, key=lambda key: key[1])
    truncated = len(keys) > MAX_MARKS
    if truncated:
        keys = keys[-MAX_MARKS:]  # the newest
    by_ref: dict[str, list[list[Any]]] = {}
    for key in keys:
        ref, offset, kind = key
        by_ref.setdefault(ref, []).append([offset, kind, *collapsed[key]])
    lanes = [
        {
            "ref": ref,
            "host": ref.partition("/")[0],
            "group": None,
            "gone": False,
            "segs": segs,
            "marks": by_ref.get(ref, []),
        }
        for ref, segs in _segments(spans, step, math.ceil(limit)).items()
    ]
    lanes.sort(key=lambda x: (min((s[0] for s in (*x["segs"], *x["marks"])), default=0), x["ref"]))
    return {
        "start": start,
        "end": end,
        "res": step,
        "mark_res": mark_step,
        "truncated": truncated,
        "stale": [],
        "lanes": lanes,
    }
