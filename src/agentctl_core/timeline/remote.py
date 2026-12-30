"""History across machines: this machine's index, merged with what the others answer to node op
`journal`. A machine that does not answer contributes its last answer and is named as stale."""

from __future__ import annotations

import importlib
import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from types import ModuleType
from typing import Any

from agentctl_core.agents import records
from agentctl_core.hosts import inventory, node
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Page, TimelineEvent
from agentctl_core.timeline import groupmap, replies

LOCAL_BUDGET_S = 2.0  # for this machine's index to reach its journal's end
CALL_TIMEOUT_S = 8.0
WAIT_S = 10.0  # for all other machines together
THREADS = 8
CACHE_S = 600.0
CACHE_MAX = 256
LIMIT_MAX = 2000

_now = time.monotonic
_lock = threading.Lock()
_slots = threading.Semaphore(THREADS)
# (host, payload without window and cursor) -> (when, the last good answer)
_cache: dict[tuple[str, str], tuple[float, Any]] = {}
_old: set[str] = set()  # hosts said to be too old, once per process


def forget() -> None:
    """Drop what this process remembers of other machines (tests)."""
    with _lock:
        _cache.clear()
        _old.clear()


def _core(name: str) -> ModuleType:
    """A module of the index side; by name, as the package's `query` and `lanes` are
    functions."""
    return importlib.import_module(f"agentctl_core.timeline.{name}")


def _asked(
    scope: str | None,
    window: tuple[str | None, str | None],
    gmap: Mapping[str, str | None] | None,
) -> tuple[Any, float, float]:
    """(the parsed scope, the window in epoch seconds)."""
    query = _core("query")
    start, end = query.parse_window(
        window[0] or None, window[1] or None, now=records.context().clock.now()
    )

    def members(group: str) -> list[str]:
        if gmap is None:
            return groupmap.members(group)
        wanted = None if group == groupmap.UNGROUPED else group
        return [ref for ref, gid in gmap.items() if gid == wanted]

    return query.parse_scope(scope, members=members), start, end


def _hosts(scope: Any, here: bool) -> tuple[bool, list[str]]:
    """Whether this machine is asked, and which others."""
    if scope.refs is not None and not scope.refs:
        return False, []  # a group without members has no history
    own = inventory.own()
    target = scope.ref.partition("/")[0] if scope.ref else scope.host
    if target:
        return target == own, [] if here or target == own else [target]
    others = [
        conf.name
        for conf in inventory.hosts()
        if not conf.local and conf.mode == "node" and not conf.error and conf.tmux
    ]
    return True, [] if here else others


def _payload(what: str, scope: Any, start: float, end: float) -> dict[str, Any]:
    payload: dict[str, Any] = {"what": what, "start": start, "end": end}
    if scope.ref:
        payload["ref"] = scope.ref
    if scope.refs is not None:
        payload["refs"] = list(scope.refs)
    if scope.host:
        payload["host"] = scope.host
    return payload


def _call(
    hosts: Sequence[str], payload: Mapping[str, Any], decode: Callable[[dict], Any]
) -> Callable[[], dict[str, Any]]:
    """Ask every host at once. The returned function waits, and gives per host that answered in
    time (answer, behind) or the error. Daemon threads: a dead host must not hold up an exit."""
    results: dict[str, Any] = {}
    waits = []
    deadline = time.monotonic() + WAIT_S

    def run(host: str, done: threading.Event) -> None:
        try:
            # Past the deadline nobody waits for the answer: dead machines must not pile up
            # threads behind the slots.
            if not _slots.acquire(timeout=max(0.0, deadline - time.monotonic())):
                raise TimeoutError("no free slot")
            try:
                left = deadline - time.monotonic()
                if left <= 0:  # the slot came just as the wait ended
                    raise TimeoutError("no free slot")
                reply = node.call(host, "journal", payload, timeout=min(CALL_TIMEOUT_S, left))
            finally:
                _slots.release()
            results[host] = (decode(reply), reply.get("behind") is True)
        except Exception as error:  # whatever a host does to us, it is what failed
            results[host] = error
        finally:
            done.set()

    for host in hosts:
        done = threading.Event()
        waits.append(done)
        threading.Thread(target=run, args=(host, done), daemon=True).start()

    def wait() -> dict[str, Any]:
        for done in waits:
            done.wait(max(0.0, deadline - time.monotonic()))
        return dict(results)

    return wait


def _answers(
    hosts: Sequence[str], payload: Mapping[str, Any], results: Mapping[str, Any]
) -> tuple[list[tuple[Any, bool]], set[str]]:
    """([(answer, is from the cache)], stale hosts)."""
    found: list[tuple[Any, bool]] = []
    stale: set[str] = set()
    outside = ("start", "end", "cursor")
    rest = json.dumps({k: v for k, v in payload.items() if k not in outside}, sort_keys=True)
    for host in hosts:
        result = results.get(host)
        key = (host, rest)
        if isinstance(result, tuple):
            answer, behind = result
            found.append((answer, False))
            if behind:
                stale.add(host)
            if "cursor" not in payload:
                _remember(key, answer)
            continue
        stale.add(host)
        _note_old(host, result)
        with _lock:
            held = _cache.get(key)
        if held and _now() - held[0] <= CACHE_S:
            found.append((held[1], True))
    return found, stale


def _remember(key: tuple[str, str], answer: Any) -> None:
    now = _now()
    with _lock:
        _cache.pop(key, None)
        _cache[key] = (now, answer)
        for other in list(_cache):
            if len(_cache) <= CACHE_MAX and now - _cache[other][0] <= CACHE_S:
                break
            del _cache[other]


def _note_old(host: str, error: Any) -> None:
    if not (isinstance(error, Refused) and error.code in ("unsupported", "planned")):
        return
    with _lock:
        if host in _old:
            return
        _old.add(host)
    log.get("timeline").warning("%s is old: it cannot tell its history", host)


def _order(event: TimelineEvent) -> tuple[float, tuple[str, int]]:
    """Where an event sorts among all of them: as each index orders its own."""
    return parse(event.ts), _core("index").id_key(event.id)


def page(
    scope: str | None,
    window: tuple[str | None, str | None],
    kinds: Sequence[str] | None,
    limit: int = 200,
    cursor: str = "",
    *,
    gmap: Mapping[str, str | None] | None = None,
    budget_s: float = LOCAL_BUDGET_S,
    progress: Callable[[int, int], None] | None = None,
    here: bool = False,
) -> Page:
    """The newest events of every machine. `here` asks no other machine; `gmap` is the caller's
    ref -> group map, else the fleet is read for it."""
    asked, start, end = _asked(scope, window, gmap)
    before = _core("query").decode_cursor(cursor) if cursor else None
    bound = before and (before[0], _core("index").id_key(before[1]))
    limit = max(1, min(limit, LIMIT_MAX))
    local, others = _hosts(asked, here)
    payload = _payload("page", asked, start, end) | {"limit": limit}
    if kinds:
        payload["kinds"] = list(kinds)
    if cursor:
        payload["cursor"] = cursor
    wait = _call(others, payload, lambda reply: replies.events(reply, limit))
    events: list[TimelineEvent] = []
    stale: set[str] = set()
    named: dict[str, str] = {}
    more = False
    if local:
        own = _core("query").local_page(
            asked,
            (start, end),
            kinds or None,
            limit,
            cursor,
            budget_s=budget_s,
            progress=progress,
        )
        events, more = list(own.events), own.more
        named.update(own.titles)
        stale.update(own.stale)
    answers, missing = _answers(others, payload, wait())
    stale |= missing
    own = inventory.own()
    for (held, has_more, titled), cached in answers:
        for ref, title in titled.items():
            # here only the journal knows an agent of another machine; its machine has its record
            if ref.partition("/")[0] != own or ref not in named:
                named[ref] = title
        fitting = [
            e
            for e in held
            if not cached or (start <= parse(e.ts) < end and (not bound or _order(e) < bound))
        ]
        events += fitting
        more = more or (has_more and bool(fitting))
    events = sorted({e.id or str(id(e)): e for e in events}.values(), key=_order, reverse=True)
    more = more or len(events) > limit
    events = events[:limit]
    if events and gmap is None:
        gmap = {} if here and asked.refs is None else groupmap.group_map()
    last = events[-1] if events and more else None
    return Page(
        tuple(groupmap.fill(events, gmap or {})),
        cursor=_core("query").encode_cursor(parse(last.ts), last.id) if last else "",
        more=last is not None,
        start=iso(start),
        end=iso(end),
        stale=tuple(sorted(stale)),
        titles={ref: named[ref] for ref in {e.ref for e in events} if ref in named},
    )


def lanes(
    scope: str | None,
    window: tuple[str | None, str | None],
    res: int | None = None,
    *,
    gmap: Mapping[str, str | None] | None = None,
    budget_s: float = LOCAL_BUDGET_S,
    progress: Callable[[int, int], None] | None = None,
    here: bool = False,
) -> dict[str, Any]:
    """Per-agent state segments and markers of every machine."""
    asked, start, end = _asked(scope, window, gmap)
    local, others = _hosts(asked, here)
    payload = _payload("lanes", asked, start, end)
    if res:
        payload["res"] = res
    wait = _call(others, payload, replies.lanes_of)
    found: list[Mapping[str, Any]] = []
    steps: list[int] = []
    stale: set[str] = set()
    truncated = False
    mark_steps: list[int] = []
    since: list[float] = []  # the oldest event each machine has of the scope
    kinds: dict[str, str] = _core("query").glyphs()
    if local:
        own = _core("query").local_lanes(
            asked,
            (start, end),
            res,
            now=records.context().clock.now(),
            budget_s=budget_s,
            progress=progress,
        )
        found += own["lanes"]
        steps.append(own["res"])
        mark_steps.append(own["mark_res"])
        stale.update(own["stale"])
        truncated = own["truncated"]
        since += [own["since"]] if own.get("since") is not None else []
    answers, missing = _answers(others, payload, wait())
    for answer, _ in answers:
        found += replies.clip(answer, start, end)
        steps.append(answer["res"])
        mark_steps.append(answer["mark_res"])
        kinds = answer["kinds"] | kinds
        truncated = truncated or answer["truncated"]
        since += [answer["since"]] if answer.get("since") is not None else []
    merged = replies.merged(found)
    if merged and gmap is None:
        gmap = {} if here and asked.refs is None else groupmap.group_map()
    step = max(steps) if steps else _core("lanes").pick_res(end - start, res)
    result = {
        "start": start,
        "end": end,
        "res": step,
        "mark_res": max(mark_steps, default=step),
        "kinds": kinds,
        "truncated": truncated,
        "stale": sorted(stale | missing),
        "since": min(since, default=None),
        "lanes": merged,
    }
    return to_dict(groupmap.fill(result, gmap or {}))


def query(
    scope: str | None,
    window: tuple[str | None, str | None],
    kinds: Sequence[str] | None,
    limit: int = 200,
) -> Page:
    return page(scope, window, kinds, limit, cursor="")
