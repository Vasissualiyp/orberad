"""Removing dead agents' records: only those that are certainly history, on the machine that holds
them, with one call per machine."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from agentctl_core import agents
from agentctl_core.agents import rails, records
from agentctl_core.hosts import fleet, inventory, node, protocol, route
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import ActlError, TmuxError
from agentctl_core.model import ids
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import Actor, Agent

QUIET_S = 600.0  # changed within this: kept
FAILURES_MAX = 20  # per host and pass
LIMIT_DEFAULT = 60
LIMIT_MAX = 500
GC_EMPTY_S = 24 * 3600.0
GC_DEAD_S = 30 * 24 * 3600.0
PROC = Path("/proc")


@dataclass(frozen=True)
class SweepItem:
    ref: str
    name: str = ""
    dead_since: str = ""
    deleted: bool = False
    code: str = ""  # why it was kept or not deleted, e.g. "human_only"
    why: str = ""


@dataclass(frozen=True)
class SweepResult:
    dry_run: bool
    items: tuple[SweepItem, ...] = ()
    skipped: dict[str, str] = field(
        default_factory=dict
    )  # host -> "stale" | "down" | "old version"
    failures: int = 0


def eligible(rec: Agent, *, now: float, pane_alive: bool, pid_alive: bool) -> tuple[bool, str]:
    """Whether the record is certainly history, else why it stays."""
    since = parse(rec.state_since) or parse(rec.last_event_at)
    checks = (
        (rec.state != "dead", "alive"),
        (bool(rec.parent), "subagent"),
        (rec.pinned, "pinned"),
        (rec.mark is not None, "marked"),  # a person's mark, even one that no longer shows
        (pane_alive, "pane alive"),
        (pid_alive, "process alive"),
        (not since or now - since < QUIET_S, "changed recently"),  # no time: keep
    )
    why = next((why for holds, why in checks if holds), "")
    return not why, why


def _pid_alive(rec: Agent) -> bool:
    """A pid that answers is the agent only when it was not handed to another program since."""
    if not rec.pid or rec.pid < 0:
        return False
    try:
        os.kill(rec.pid, 0)
        cmdline = (PROC / str(rec.pid) / "cmdline").read_bytes()
    except (ProcessLookupError, PermissionError, OverflowError):
        return False
    except FileNotFoundError:
        return not (PROC / "self").exists()  # without /proc the probe is all there is
    except OSError:
        return True  # unreadable: keep when unsure
    return rec.kind.encode() in cmdline


def _check(rec: Agent) -> tuple[bool, str]:
    pane = pid = False
    if rec.state == "dead":  # a live one is kept without asking tmux about it
        pid = _pid_alive(rec)
        try:
            pane = records.pane_of(records.server_of(rec), rec) is not None
        except TmuxError:  # no server, no pane
            pane = False
    return eligible(rec, now=records.context().clock.now(), pane_alive=pane, pid_alive=pid)


def _limit(value: Any) -> int:
    return max(1, min(value, LIMIT_MAX)) if type(value) is int else LIMIT_DEFAULT


def local_sweep(payload: dict[str, Any]) -> dict[str, Any]:
    """The node op "sweep": this machine's own dead records."""
    actor, spawner = protocol.actor_from(payload), payload.get("only_spawned_by")
    dry_run = payload.get("dry_run", True) is not False
    # "unknown" is nobody in particular: it started none of them
    theirs = [] if spawner == rails.UNKNOWN else agents.list_agents()
    found = [r for r in theirs if spawner in (None, r.spawned_by) and _check(r)[0]]
    items: list[SweepItem] = []
    failures = 0
    for rec in sorted(found, key=lambda r: parse(r.state_since))[: _limit(payload.get("limit"))]:
        item = SweepItem(ids.ref(rec.host, rec.key), rec.name or "", rec.state_since)
        if not dry_run:
            try:  # it may have come back since it was listed
                keep, why = _check(agents.get(item.ref))
                if not keep:
                    item = replace(item, code="kept", why=why)
                else:
                    route.local_call("delete", item.ref, actor=actor)
                    item = replace(item, deleted=True)
            except ActlError as error:
                item = replace(item, code=error.code, why=str(error))
                failures += 1
        items.append(item)
        if failures >= FAILURES_MAX:
            break
    return to_dict(SweepResult(dry_run, tuple(items), failures=failures))


def sweep(
    *,
    actor: Actor,
    dry_run: bool = True,
    limit: int = LIMIT_DEFAULT,
    hosts: Sequence[str] | None = None,
    only_spawned_by: str | None = None,
) -> SweepResult:
    """Sweep this machine and the node hosts. A dry run asks them all at once; a real run goes
    one after the other, so that `limit` holds over all of them."""
    limit = _limit(limit)
    data = {d.conf.name: d for d in fleet.host_data()}
    named = (
        [d.conf for d in data.values()]
        if hosts is None
        else map(inventory.get, dict.fromkeys(hosts))
    )
    # agentless and switched-off machines hold no records; unpolled ones are left alone
    confs = [c for c in named if c.local or (c.mode == "node" and (c.tmux or hosts is not None))]
    now = records.context().clock.now()
    skipped = {c.name: "stale" for c in confs if fleet.stale(data[c.name], now)}
    names = [c.name for c in confs if c.name not in skipped]
    payload = {
        "dry_run": dry_run,
        "only_spawned_by": only_spawned_by,
        "actor": protocol.actor_to(actor),
    }

    def ask(host: str, most: int) -> tuple[list[SweepItem], int]:
        try:
            return _read(node.call(host, "sweep", {**payload, "limit": most}), host, most)
        except ActlError as error:
            old = (
                error.code == "unsupported"
                or getattr(error, "extra", {}).get("status") == "version"
            )
            skipped[host] = "old version" if old else "down"
            return [], 0
        finally:
            if not dry_run:
                fleet.touch(host)

    if dry_run:
        with ThreadPoolExecutor(fleet.WORKERS) as pool:
            answers = list(pool.map(lambda host: ask(host, limit), names))
    else:
        answers, deleted = [], 0
        for host in names:
            if deleted < limit:
                answers.append(ask(host, limit - deleted))
                deleted += sum(item.deleted for item in answers[-1][0])
    items = sorted(
        (i for found, _ in answers for i in found), key=lambda i: (parse(i.dead_since), i.ref)
    )
    # a real run reports everything it did, so only the list of a dry run is cut
    shown = items[:limit] if dry_run else items
    return SweepResult(dry_run, tuple(shown), skipped, sum(failed for _, failed in answers))


def _read(result: Mapping[str, Any], host: str, most: int) -> tuple[list[SweepItem], int]:
    """A node's answer: only items about its own agents, and no more than were asked for."""
    found = []
    raw = result.get("items")
    for data in raw[:most] if isinstance(raw, list) else []:
        try:
            item = from_dict(SweepItem, data)
        except (TypeError, ValueError):
            continue
        if item.ref.startswith(f"{host}/"):
            found.append(item)
    failures = result.get("failures")
    return found, failures if type(failures) is int and 0 <= failures <= most else 0


def gc(*, now: float, cap: int = LIMIT_MAX) -> tuple[str, ...]:
    """Automatic hygiene of this machine: dead agents that never got a task after a day, any dead
    one after a month. Returns the refs deleted (their groups are the caller's)."""
    deleted: list[str] = []
    for rec in agents.list_agents():
        age = now - (parse(rec.state_since) or now)
        empty = not rec.task and not rec.last_prompt
        if len(deleted) >= cap:
            break
        if not (age > GC_DEAD_S or (empty and age > GC_EMPTY_S)) or not _check(rec)[0]:
            continue
        ref = ids.ref(rec.host, rec.key)
        try:
            route.local_call("delete", ref, actor=Actor("core", human=True))
        except ActlError:
            continue
        deleted.append(ref)
    return tuple(deleted)
