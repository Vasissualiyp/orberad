"""The operations that reach several machines at once: deleting dead records and searching
conversations. Each machine is believed only about its own agents."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

from agentctl_core.hosts import fleet, inventory, webops
from agentctl_core.hosts.reach import garbled, not_agentless, ref_of, remote, resolve
from agentctl_core.hosts.webops import local_call
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.model.types import Actor, DeleteResult, SearchResult

SEARCH_TIMEOUT_S = 12.0  # a machine stops searching by itself before this


def delete_dead(
    refs: Sequence[str], *, actor: Actor, dry_run: bool = False
) -> tuple[DeleteResult, ...]:
    """One result for each ref, in the order asked; a refusal or a down machine stops nothing."""
    results: dict[int, DeleteResult] = {}
    wanted: dict[str, list[tuple[int, str]]] = {}
    for index, text in enumerate(refs):
        try:
            rec = not_agentless(resolve(text))
        except ActlError as error:
            results[index] = DeleteResult(text, False, code=error.code, why=str(error))
            continue
        wanted.setdefault(rec.host, []).append((index, ref_of(rec)))
    for host, found in wanted.items():
        for first in range(0, len(found), webops.REFS_MAX):
            indexes, chunk = zip(*found[first : first + webops.REFS_MAX], strict=True)
            done = _delete_on(host, list(chunk), actor, dry_run)
            results.update(zip(indexes, done, strict=True))
    return tuple(results[index] for index in range(len(refs)))


def _delete_on(host: str, refs: list[str], actor: Actor, dry_run: bool) -> Sequence[DeleteResult]:
    if host == inventory.own():
        return local_call("delete_dead", tuple(refs), actor=actor, dry_run=dry_run)
    payload = {"refs": refs, "dry_run": dry_run}
    answers = ("results", "DeleteResult*")
    try:
        done = remote(host, "delete_dead", payload, actor, answers, write=not dry_run)
        if [result.ref for result in done] != refs:  # it may speak of the records asked only
            raise garbled(host)
    except ActlError as error:
        return [DeleteResult(ref, False, code=error.code, why=str(error)) for ref in refs]
    if gone := [r.ref.partition("/")[2] for r in done if r.deleted]:
        fleet.drop(host, gone)
    return done


def search(
    query: str,
    *,
    refs: Sequence[str] | None = None,
    hosts: Sequence[str] | None = None,
    limit: int = 50,
) -> SearchResult:
    """The conversations of the agents `refs`, else of the machines `hosts`, else of all."""
    if len(query) > webops.QUERY_MAX:
        raise Refused("bad_request", f"search for at most {webops.QUERY_MAX} characters")
    limit, own = max(1, min(limit, 200)), inventory.own()
    targets, partial = _machines(hosts) if refs is None else _by_host(refs)
    alone = len(targets) == 1 and own not in targets
    # this machine first, also with nothing to search here: a bad query is refused at once
    local = local_call("search", query, refs=targets.pop(own, []), limit=limit)

    def ask(job: tuple[str, list[str] | None]) -> SearchResult:
        host, chunk = job
        payload = {"query": query, "refs": chunk, "limit": limit}
        answers = ("result", "SearchResult")
        try:
            found = remote(
                host, "search", payload, None, answers, write=False, timeout=SEARCH_TIMEOUT_S
            )
        except ActlError as error:
            if alone and error.code == "unsupported":
                raise
            return SearchResult(partial=True)
        kept = tuple(hit for hit in found.hits if hit.ref.startswith(f"{host}/"))
        return SearchResult(kept, found.partial or len(kept) < len(found.hits))

    size = webops.REFS_MAX
    jobs = [
        (host, None if chosen is None else chosen[first : first + size])
        for host, chosen in targets.items()
        for first in range(0, 1 if chosen is None else len(chosen), size)
    ]
    with ThreadPoolExecutor(fleet.WORKERS) as pool:
        answered = [local, *pool.map(ask, jobs)]
    hits = sorted(
        (hit for answer in answered for hit in answer.hits),
        key=lambda h: (-parse(h.ts), h.ref, h.turn),
    )
    partial = partial or any(answer.partial for answer in answered) or len(hits) > limit
    return SearchResult(tuple(hits[:limit]), partial)


def _by_host(refs: Sequence[str]) -> tuple[dict[str, list[str] | None], bool]:
    """The full refs of each machine, and whether any of several was left out."""
    found: dict[str, list[str] | None] = {}
    left_out = False
    for text in refs:
        try:
            rec = not_agentless(resolve(text))
        except (NotFound, Refused):
            if len(refs) == 1:
                raise
            left_out = True
            continue
        found.setdefault(rec.host, []).append(ref_of(rec))
    return found, left_out


def _machines(hosts: Sequence[str] | None) -> tuple[dict[str, list[str] | None], bool]:
    """The machines to search whole (None for their refs), and whether any was left out."""
    if hosts is None:
        data = [d for d in fleet.host_data() if d.conf.local or d.conf.mode == "node"]
        names = [d.conf.name for d in data if d.status in fleet.CURRENT]
        return dict.fromkeys(names), len(names) < len(data)
    confs = [inventory.get(host) for host in dict.fromkeys(hosts)]
    names = [c.name for c in confs if c.local or c.mode != "agentless"]
    return dict.fromkeys(names), len(names) < len(confs)
