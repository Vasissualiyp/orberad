"""Delete, continue, wait and run, and the one answer the program gives by itself."""

from __future__ import annotations

import contextlib
import os
import shutil
from collections.abc import Sequence
from pathlib import Path

from agentctl_core.agents import rails, records, watch
from agentctl_core.agents.results import RunResult, WaitResult
from agentctl_core.agents.revive import forget, journal
from agentctl_core.agents.send import send
from agentctl_core.agents.start import PRETRUST, start
from agentctl_core.agents.stop import kill as end
from agentctl_core.harness import registry
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.paths import expand_user
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent, Answer, DeleteResult, StartSpec

DONE_STATES = ("done", "idle", "waiting_input", "needs_permission", "error", "limited", "dead")
PRETRUST_S = 120.0
TRUST_LABEL = "Yes, I trust this folder"


def delete(ref: str | Agent, *, actor: Actor, expect_since: str | None = None) -> str:
    """Remove a dead record with its subagents and run directory; returns its ref."""
    rec = records.fetch(ref)
    rails.check(actor, "delete", rec, expect_since)
    ctx = records.context()
    for sub in ctx.store.all():
        if sub.parent == rec.key:
            ctx.store.remove(sub.key)
    ctx.store.remove(rec.key)
    if rec.run_dir:
        root, directory = ctx.paths.run_dir.resolve(), Path(rec.run_dir).resolve()
        if root in directory.parents:
            shutil.rmtree(directory, ignore_errors=True)
    forget(rec.key)
    journal("agent.deleted", rec, actor.surface)
    return ids.ref(rec.host, rec.key)


def delete_dead(
    refs: Sequence[str], *, actor: Actor, dry_run: bool = False
) -> tuple[DeleteResult, ...]:
    """Delete exactly the records named, one result each; a refusal stops nothing."""
    results = []
    for asked in refs:
        ref, eligible = asked, False
        try:
            rec = records.fetch(asked)
            ref = ids.ref(rec.host, rec.key)
            rails.check(actor, "delete", rec)
            eligible = True
            if not dry_run:
                delete(rec, actor=actor)
            results.append(DeleteResult(ref, True, deleted=not dry_run))
        except ActlError as error:
            results.append(DeleteResult(ref, eligible, code=error.code, why=str(error)))
    return tuple(results)


def continue_(*, kind: str | None = None, actor: Actor) -> list[str]:
    """Send "continue" to the limited agents whose limit has ended; returns their refs."""
    rails.check(actor, "continue", None)
    sent = []
    for rec in records.list_agents(include_dead=False):
        if rec.parent or rec.state != "limited" or kind not in (None, rec.kind):
            continue
        try:
            continue_one(rec, actor=actor)
        except ActlError as error:  # this one cannot take it now; the others still can
            log.get("lifecycle").debug("%s: %s", rec.key, error)
            continue
        sent.append(ids.ref(rec.host, rec.key))
    return sent


def continue_one(ref: str | Agent, *, actor: Actor) -> Agent:
    """Send "continue" to one limited agent whose limit has ended."""
    rec = records.fetch(ref)
    rails.check(actor, "continue", rec)
    if rec.state != "limited":
        raise Refused("bad_request", "the agent is not limited")
    reset = rec.limit.reset_at if rec.limit else None
    if reset is not None and reset > records.context().clock.now():
        raise Refused("busy", "its limit has not ended yet")
    out = send(rec, "continue", actor=actor, expect_since=rec.state_since)
    journal("agent.continued", rec, actor.surface)
    return out


def wait(
    refs: Sequence[str],
    *,
    states: Sequence[str] = DONE_STATES,
    timeout: float = 600.0,
    any_: bool = False,
    poll: float = 0.5,
) -> WaitResult:
    """Until every agent (with `any_`: one of them) is in one of `states`, is dead or is gone."""
    ctx = records.context()
    seen = {rec.key: rec for rec in map(records.fetch, refs)}
    deadline = ctx.clock.monotonic() + timeout
    while True:
        watch.maybe_sweep()
        done, pending = [], []
        for key, last in seen.items():
            rec = ctx.store.get(key)
            seen[key] = rec or last
            finished = rec is None or rec.state == "dead" or rec.state in states
            (done if finished else pending).append(seen[key])
        met = not pending or (any_ and bool(done))
        if met or ctx.clock.monotonic() >= deadline:
            break
        ctx.clock.sleep(poll)
    cards = (tuple(map(records.card, group)) for group in (done, pending))
    return WaitResult(*cards, timed_out=not met)


def run(
    spec: StartSpec,
    *,
    timeout: float = 1800.0,
    out: str | None = None,
    force: bool = False,
    kill: bool = False,
) -> RunResult:
    """Start an agent with a prompt, wait for it to finish and return what it said."""
    if not (spec.prompt or "").strip():
        raise Refused("bad_request", "a run needs a prompt")
    target = _out_path(out, force) if out is not None else None
    started = start(spec)
    waited = wait([ids.ref(started.host, started.key)], timeout=timeout)
    ctx = records.context()
    rec = ctx.store.get(started.key) or started
    text = _said(rec)
    if target is not None:
        _write(target, text, force)
    state = rec.state
    if kill and state != "dead":
        with contextlib.suppress(Refused, NotFound):  # it moved on or left by itself
            rec = end(rec, actor=spec.actor, expect_since=rec.state_since)
    path = None if target is None else str(target)
    return RunResult(records.card(rec), state, text, waited.timed_out, path)


def _said(rec: Agent) -> str:
    harness = registry.get(rec.kind)
    if "transcript" in harness.caps:
        try:
            for turn in reversed(harness.transcript(rec, limit=5).turns):
                if turn.role == "assistant" and turn.text:
                    return turn.text
        except (ActlError, OSError) as error:
            log.get("lifecycle").debug("%s: %s", rec.key, error)
    return rec.last_output


def _out_path(out: str, force: bool) -> Path:
    """Where the output goes, refused before anything starts when it may not be written."""
    path = Path(os.path.abspath(expand_user(out)))
    paths = records.context().paths
    real = path.parent.resolve() / path.name
    if any(root.resolve() in real.parents for root in (paths.state_dir, paths.run_dir)):
        raise Refused("bad_request", "the output file cannot be in the program's state directory")
    if path.is_symlink() or (path.exists() and not (force and path.is_file())):
        raise Refused("bad_request", f"the output file exists: {path}")
    if not path.parent.is_dir():
        raise Refused("bad_request", f"not a directory: {path.parent}")
    return path


def _write(path: Path, text: str, force: bool) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_TRUNC if force else os.O_EXCL)
    try:
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as handle:
            handle.write(text)
    except OSError as error:
        raise Refused("bad_request", f"cannot write {path}: {error.strerror}") from None


def pretrust() -> None:
    """Answer Claude's trust dialog of an agent a person started with pretrust on: the only
    answer the program gives by itself, within two minutes of the start."""
    ctx = records.context()
    for rec in ctx.store.all():
        marker = Path(rec.run_dir or "") / PRETRUST
        if not rec.run_dir or not marker.exists():
            continue
        fresh = rec.state != "dead" and ctx.clock.now() - parse(rec.started_at) < PRETRUST_S
        asked = rec.question if rec.state == "waiting_input" else None
        trust = asked is not None and (asked.kind, asked.id) == ("screen", "trust")
        if fresh and not trust:
            continue
        try:
            marker.unlink()  # first: whoever removes it answers, and only once
            if fresh:
                choice = Answer(parts=({"key": "q0", "values": [TRUST_LABEL]},))
                registry.get(rec.kind).answer(rec, choice)
                journal("agent.pretrusted", rec, "watch")
        except (ActlError, OSError) as error:
            log.get("lifecycle").warning("%s: the trust dialog is not answered: %s", rec.key, error)
