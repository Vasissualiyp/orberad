"""Bring dead agents back, also after a reboot.

<state>/revive.json remembers which agents ran on which tmux server. A server that vanished
without its agents being ended (a crash, a reboot) leaves its entry behind: those are pending."""

from __future__ import annotations

import contextlib
import fcntl
import os
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from agentctl_core.agents import rails, records
from agentctl_core.agents.records import context as current
from agentctl_core.agents.results import BootResult
from agentctl_core.agents.watch import _alive
from agentctl_core.harness import registry
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model import ids
from agentctl_core.model.state import ENDED
from agentctl_core.model.types import Actor, Agent, Event, StartSpec
from agentctl_core.tmux.panes import PaneInfo

EVERY_S = 45.0
DAY_S = 86400.0


def journal(name: str, rec: Agent, origin: str) -> None:
    ctx = records.context()
    scope, ts = ids.ref(rec.host, rec.key), iso(clock=ctx.clock)
    ctx.journal.append(Event(name, {"key": rec.key}, scope=scope, origin=origin, ts=ts))


def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def _order() -> list[Any]:
    """Now, on the clock that orders hooks: a late hook of the old process is older."""
    try:
        uptime = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return ["clock", time.time()]
    return [boot_id(), uptime]


def _store() -> JsonStore:
    ctx = records.context()
    return JsonStore(ctx.paths.state_dir / "revive.json", clock=ctx.clock)


def _entries(data: dict) -> dict[str, dict]:
    return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("keys")}


def update(records: Sequence[Agent], panes: Sequence[PaneInfo], *, force: bool = False) -> None:
    """Note which live agents run on which server, at most every 45 s."""
    ctx = current()
    now, boot = ctx.clock.now(), boot_id()
    newest = max((parse(e.get("seen")) for e in _entries(_store().read()).values()), default=0.0)
    if not force and now - newest < EVERY_S:
        return
    running: dict[str, list[str]] = {}
    for rec in records:
        ended = rec.state == "dead" or rec.parent or rec.origin == "discovered"
        if not ended and rec.session_id and rec.cwd and rec.tmux and rec.tmux.server_pid:
            running.setdefault(str(rec.tmux.server_pid), []).append(rec.key)
    alive = {str(p.server_pid) for p in panes}
    oldest = now - ctx.config.get("revive.max_age_days", 30) * DAY_S

    def change(data: dict) -> dict | None:
        entries, before = _entries(data), _entries(data)
        for pid, entry in list(entries.items()):
            if entry.get("boot") != boot and pid in running:  # the pid is used again
                entries[f"{pid}:{entry.get('boot')}"] = entries.pop(pid)
            elif entry.get("boot") == boot and pid in alive and pid not in running:
                del entries[pid]  # the server lives: its agents ended one by one
        for pid, keys in running.items():
            entries[pid] = {"seen": iso(now), "boot": boot, "keys": sorted(keys)}
        kept = {k: v for k, v in entries.items() if parse(v.get("seen")) > oldest}
        return None if kept == before else kept

    _store().update(change)


def _pending() -> list[tuple[Agent, float]]:
    """(record, when last seen running) of the dead agents of vanished servers, newest first."""
    found = {
        r.key: r
        for r in records.list_agents()
        if r.state == "dead" and r.session_id and r.extra.get(ENDED) != "person"
    }
    boot = boot_id()
    seen: dict[str, float] = {}
    for pid, entry in _entries(_store().read()).items():
        if entry.get("boot") == boot and _alive(int(pid)):
            continue
        for key in entry["keys"]:
            if key in found:
                seen[key] = max(seen.get(key, 0.0), parse(entry.get("seen")))
    order = sorted(seen, key=lambda k: (seen[k], found[k].last_event_at), reverse=True)
    return [(found[k], seen[k]) for k in order]


def revive_pending() -> tuple[Agent, ...]:
    return tuple(rec for rec, _ in _pending())


def forget(key: str) -> None:
    """Never offer this agent after a reboot: it was ended or removed on purpose, or is back."""

    def change(data: dict) -> dict | None:
        entries = _entries(data)
        if not any(key in e["keys"] for e in entries.values()):
            return None
        for entry in entries.values():
            entry["keys"] = [k for k in entry["keys"] if k != key]
        return _entries(entries)

    try:
        _store().update(change)
    except (ActlError, OSError) as error:  # a kill must not fail over this list
        log.get("revive").warning("cannot update the revive list: %s", error)


def discard() -> int:
    """Drop the pending list; returns how many agents it held."""
    keys = [rec.key for rec in revive_pending()]
    for key in keys:
        forget(key)
    return len(keys)


@contextlib.contextmanager
def _lock() -> Iterator[None]:
    """One revive at a time: two would resume the same session twice."""
    path = records.context().paths.state_dir / "revive.lock"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def revive(ref: str | Agent, *, actor: Actor, expect_since: str | None = None) -> Agent:
    """Resume a dead agent's session in the same record, in a new window."""
    # imported here: start reaches stop, which imports this module
    from agentctl_core.agents.start import PRETRUST, admit, environment, open_window

    ctx = records.context()
    with _lock():
        rec = records.fetch(ref)
        rails.check(actor, "revive", rec, expect_since)
        harness = registry.get(rec.kind)
        if "resume" not in harness.caps or not rec.session_id:
            raise Refused("unsupported", f"this {harness.label} session cannot be resumed")
        if not os.path.isdir(rec.cwd):
            raise Refused("bad_request", f"not a directory: {rec.cwd!r}")
        from agentctl_core.agents.models import resolve

        model = resolve(rec.kind, rec.model)
        admit(actor)  # a revive is a start: the same limits
        run_dir = ctx.paths.agent_run_dir(rec.key)
        run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        (run_dir / PRETRUST).unlink(missing_ok=True)
        session = rec.tmux.session if rec.tmux and not rec.tmux.session.isdigit() else None
        # Written before the harness runs, so that its first hooks find a live record.
        fields = {
            "tmux": None,
            "pid": None,
            "run_dir": str(run_dir),
            "transcript_path": None,  # no hook yet: a dialog may come before the first one
            "started_at": iso(clock=ctx.clock),
            "hook_order": _order(),
            ENDED: None,
        }
        dead_since = rec.state_since
        idle = ctx.store.set_state(
            rec.key, "idle", source=actor.surface, event="revive", fields=fields,
            expect_since=dead_since, reviving=True,
        )  # fmt: skip
        try:
            env = environment(StartSpec(rec.kind, rec.cwd, actor), ctx, rec.key)
            server, pane = open_window(
                ctx, harness, idle, env=env, session=session, model=model,
                resume=rec.session_id, again=True,
            )  # fmt: skip
            loc = {"tmux": pane.loc(server.socket), "pid": pane.pane_pid}
            back = ctx.store.set_fields(rec.key, loc, source=actor.surface)
        except BaseException:
            with contextlib.suppress(Exception):
                old = {"tmux": rec.tmux, "transcript_path": rec.transcript_path}
                ctx.store.set_state(
                    rec.key, "dead", source=actor.surface, event="revive", fields=old
                )
            raise
        forget(rec.key)
    journal("agent.revived", rec, actor.surface)
    return back


def revive_boot(*, actor: Actor, dry_run: bool = False) -> BootResult:
    """Unattended, once per boot: the agents seen lately, newest first, up to a limit."""
    ctx = records.context()
    marker = JsonStore(ctx.paths.state_dir / "revive-boot.json", clock=ctx.clock)
    boot = boot_id()
    pending = _pending()
    if marker.read().get("boot") == boot:
        return BootResult(pending=len(pending), skipped="already done since this boot")
    oldest = ctx.clock.now() - ctx.config.get("revive.boot_max_age_days", 7) * DAY_S
    most = int(ctx.config.get("revive.boot_max_agents", 12))
    chosen = [rec for rec, seen in pending if seen > oldest][:most]
    if dry_run:
        cards = tuple(map(records.card, chosen))
        return BootResult(pending=len(pending) - len(chosen), would_start=cards)
    marker.write({"boot": boot})
    started, failed = [], []
    for rec in chosen:
        try:
            started.append(records.card(revive(rec, actor=actor)))
        except ActlError as error:
            failed.append({"ref": ids.ref(rec.host, rec.key), "why": str(error)})
    return BootResult(tuple(started), tuple(failed), pending=len(pending) - len(started))
