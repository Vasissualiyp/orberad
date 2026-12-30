"""The sweep that sees what no hook says: dead panes, dialogs and subagents."""

from __future__ import annotations

import os
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from agentctl_core.agents import records
from agentctl_core.harness import prompts, registry
from agentctl_core.harness.base import SubInfo
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.model import ids
from agentctl_core.model.state import PROTECTED
from agentctl_core.model.types import Agent

STAMP = "watch.stamp"  # its mtime is the last sweep of any process
INLINE_EVERY_S = 3.0
FIRST_HOOK_S = 600.0  # a record with no hook yet and younger than this is watched for dialogs
QUIET_S = 6.0  # a working agent this long without an event is looked at
CAPTURE_LINES = 60
WORKING_EVERY_S = 5.0  # and then no more often than this
PROMPT_EVERY_S = 10.0  # an open prompt may be answered by hand, which no hook says
PROMPT_AFTER_S = 3.0  # the hook fires before the dialog is drawn
ON_ACTIVITY = ("done", "idle", "waiting_input", "needs_permission", "error", "limited")
MAX_KEY_ID = 64

_seen: dict[str, int] = {}  # key -> pane activity at the worker's last capture
_captured: dict[str, float] = {}  # key -> monotonic time of the last capture in this process
_policed: dict[str, str] = {}  # key -> the denied model already reported
TMP_AGE_S = 3600.0


@dataclass(frozen=True)
class SweepReport:
    checked: int
    dead: tuple[str, ...]  # keys marked dead
    scraped: tuple[str, ...]  # keys whose screen was read
    subagents: int  # subagent records written or removed
    ms: float


def sweep(*, budget_s: float = 1.5, seen: dict[str, int] | None = None) -> SweepReport:
    """One pass over the records. Never raises."""
    try:
        return _sweep(budget_s, {} if seen is None else seen)
    except Exception as error:
        log.get("watch").warning("sweep failed: %s", error)
        return SweepReport(0, (), (), 0, 0.0)


def maybe_sweep() -> SweepReport | None:
    """An inline sweep, unless some process has swept within the last few seconds."""
    try:
        stamp = records.context().paths.state_dir / STAMP
        # The file's time is the system's, so it is compared with the system's clock.
        if stamp.exists() and stamp.stat().st_mtime > time.time() - INLINE_EVERY_S:
            return None
        stamp.touch(mode=0o600)
    except (ActlError, OSError) as error:
        log.get("watch").debug("no inline sweep: %s", error)
        return None
    return sweep(budget_s=1.0)


def run_pass(stop: Any) -> None:
    """The worker's one pass."""
    sweep(budget_s=1.5, seen=_seen)


def _sweep(budget_s: float, seen: dict[str, int]) -> SweepReport:
    ctx = records.context()
    start = ctx.clock.monotonic()
    (ctx.paths.state_dir / STAMP).touch(mode=0o600)
    recs = {r.key: r for r in ctx.store.all()}
    live = [r for r in recs.values() if r.state != "dead" and r.parent is None and r.tmux]
    dead, panes = _liveness(live)
    for key in dead:
        recs.pop(key)
    written = _orphans(recs.values())
    live = [r for r in live if r.key in panes and r.key not in dead]
    deadline = start + budget_s
    scraped = []
    # the longest unread first, so a short budget starves nobody
    # a discovered agent's screen is read by discovery, until global hooks report for it
    own = [r for r in live if r.origin != "discovered" or r.transcript_path]
    for rec in sorted(own, key=lambda r: _captured.get(r.key, float("-inf"))):
        if ctx.clock.monotonic() >= deadline:
            break
        try:
            if _scrape(rec, panes[rec.key], seen):
                scraped.append(rec.key)
        except Exception as error:
            log.get("watch").debug("%s: %s", rec.key, error)
    for rec in live:
        if ctx.clock.monotonic() >= deadline:
            break
        try:
            written += _subagents(rec, recs.values())
        except Exception as error:
            log.get("watch").debug("%s: %s", rec.key, error)
    ms = (ctx.clock.monotonic() - start) * 1000
    report = SweepReport(len(live) + len(dead), tuple(dead), tuple(scraped), written, ms)
    _upkeep(report, live, panes, deadline)
    return report


def _upkeep(report: SweepReport, live: list[Agent], panes: dict[str, Any], deadline: float) -> None:
    """What else a pass does; one failing step stops no other."""
    # imported here: these import this module
    from agentctl_core.agents.discover import sweep_extra
    from agentctl_core.agents.lifecycle import pretrust
    from agentctl_core.agents.models import police
    from agentctl_core.agents.revive import update

    ctx = records.context()

    def remember() -> None:
        update(ctx.store.all(), [*ctx.tmux().panes(), *panes.values()])

    def clean() -> None:  # temporary files of writes that a stopped hook never finished
        for path in ctx.paths.records_dir.glob(".*.tmp"):
            if path.stat().st_mtime < time.time() - TMP_AGE_S:
                path.unlink(missing_ok=True)

    steps = [pretrust, remember, clean]
    if ctx.clock.monotonic() < deadline:
        steps.append(lambda: sweep_extra(report))
        steps += [lambda r=rec: police(r, _policed) for rec in live]
    for step in steps:
        try:
            step()
        except Exception as error:
            log.get("watch").debug("upkeep: %s", error)


def _liveness(live: list[Agent]) -> tuple[list[str], dict[str, Any]]:
    """Mark dead what has no process any more. Returns (dead keys, key -> pane of the rest).
    A socket that cannot be asked gives no verdict on its records."""
    listings: dict[str, dict[tuple[str, int], Any] | None] = {}
    dead: list[str] = []
    panes: dict[str, Any] = {}
    for rec in live:
        socket = rec.tmux.socket
        if socket not in listings:
            listings[socket] = _list_panes(rec)
        found = listings[socket]
        if found is None:
            continue
        loc = rec.tmux
        matches = (
            p for (i, s), p in found.items() if i == loc.pane_id and loc.server_pid in (None, s)
        )
        pane = next(matches, None)
        # tmux vouches for the process of a pane it lists; only another pid needs asking
        if pane and not pane.dead and (rec.pid in (None, pane.pane_pid) or _alive(rec.pid)):
            panes[rec.key] = pane
        elif _mark_dead(rec):
            dead.append(rec.key)
    return dead, panes


def _list_panes(rec: Agent) -> dict[tuple[str, int], Any] | None:
    try:
        server = records.server_of(rec)
        if server.socket != records.context().tmux().socket:
            server.server_pid = None  # one listing serves records of every server on this socket
        return {(p.pane_id, p.server_pid): p for p in server.panes()}
    except ActlError as error:
        log.get("watch").debug("cannot list %s: %s", rec.tmux.socket, error)
        return None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _mark_dead(rec: Agent) -> bool:
    try:
        store, since = records.context().store, rec.state_since
        store.set_state(rec.key, "dead", source="watch", event="watch", expect_since=since)
    except ActlError:  # it moved while we looked: the next sweep decides
        return False
    return True


def _orphans(recs: Iterable[Agent]) -> int:
    """Remove subagent records whose parent is dead or gone."""
    recs = list(recs)
    alive = {r.key for r in recs if r.state != "dead"}
    orphans = [r.key for r in recs if r.parent is not None and r.parent not in alive]
    for key in orphans:
        records.context().store.remove(key)
    return len(orphans)


def _wanted(rec: Agent, pane: Any, seen: dict[str, int]) -> bool:
    """Whether the screen can tell something the record does not."""
    ctx = records.context()
    now = ctx.clock.now()
    since = ctx.clock.monotonic() - _captured.get(rec.key, float("-inf"))
    if not prompts.hooked(rec) and now - parse(rec.started_at) < FIRST_HOOK_S:
        return True  # no hook yet: a dialog before the first one only shows on the screen
    question = rec.question.kind if rec.state == "waiting_input" and rec.question else ""
    if rec.state == "needs_permission" and not (rec.permission and rec.permission.options):
        return True
    if question == "screen":
        return True
    changed = seen.get(rec.key) != pane.activity
    if rec.state in ON_ACTIVITY and changed:
        return True
    if (rec.state == "needs_permission" or question == "claude") and since >= PROMPT_EVERY_S:
        return now - parse(rec.state_since) > PROMPT_AFTER_S
    quiet = rec.state == "working" and now - parse(rec.last_event_at) > QUIET_S
    return quiet and since >= WORKING_EVERY_S  # its spinner changes the pane on every pass


def _scrape(rec: Agent, pane: Any, seen: dict[str, int]) -> bool:
    ctx = records.context()
    harness = registry.get(rec.kind)
    if "scrape" not in harness.caps or not _wanted(rec, pane, seen):
        return False
    _captured[rec.key] = ctx.clock.monotonic()
    server = records.server_of(rec)
    text = server.capture(rec.tmux.pane_id, lines=CAPTURE_LINES)
    patch = harness.scrape(text, rec)
    seen[rec.key] = pane.activity
    if patch is not None:
        # Only while the record is in the state it was read in, decided under the store's lock:
        # a hook that moved it meanwhile knows better than the screen read before it.
        fields = {k: v for k, v in patch.fields.items() if k not in PROTECTED}
        state = patch.state or rec.state
        try:
            ctx.store.set_state(
                rec.key, state, source="scrape", event="scrape", fields=fields,
                expect_since=rec.state_since,
            )  # fmt: skip
        except Refused:
            seen.pop(rec.key, None)  # read it again next time
    return True


def _sub_key(rec: Agent, info: SubInfo) -> str:
    return f"{rec.kind}-sub-{info.id}"[: len(rec.kind) + 1 + MAX_KEY_ID]


def _subagents(rec: Agent, recs: Iterable[Agent]) -> int:
    """Write what the harness says about this agent's subagents; returns the records changed."""
    harness = registry.get(rec.kind)
    if "subagents" not in harness.caps:
        return 0
    store = records.context().store
    known = {r.key: r for r in recs if r.parent == rec.key}
    infos = {_sub_key(rec, i): i for i in harness.subagents(rec)}
    written = 0
    for key, info in infos.items():
        try:
            written += _write_sub(rec, key, info, known.get(key))
        except (Refused, ValueError) as error:
            log.get("watch").debug("%s: %s", key, error)
    for key in known.keys() - infos.keys():
        store.remove(key)
        written += 1
    return written


def _write_sub(rec: Agent, key: str, info: SubInfo, old: Agent | None) -> int:
    ctx = records.context()
    now = iso(clock=ctx.clock)
    attention = info.attention if info.state == "error" else ""
    fields = {"last_output": info.last_output, "last_event_at": info.last_event_at or now}
    if old is None:
        if not ids.valid_key(key) or ctx.store.tombstoned(key):
            return 0
        new = Agent(
            key=key, host=rec.host, kind=rec.kind, parent=rec.key, origin="subagent",
            state=info.state, state_since=info.last_event_at or now, source="watch",
            task=info.title or info.prompt[:80], last_prompt=info.prompt, model=info.model,
            transcript_path=info.transcript_path or None, session_id=info.session_id or info.id,
            cwd=rec.cwd, project=rec.project, branch=rec.branch, attention=attention,
            started_at=info.started_at or now, **fields,
        )  # fmt: skip
        ctx.store.create(new)
    elif old.state != info.state:
        fields["attention"] = attention
        ctx.store.set_state(key, info.state, source="watch", event="watch", fields=fields)
    elif old.last_output != info.last_output or (
        info.last_event_at and old.last_event_at != info.last_event_at
    ):
        ctx.store.set_fields(key, fields, source="watch")
    else:
        return 0
    return 1
