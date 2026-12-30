"""A new agent continues the work of another one, from a package of files about it."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from agentctl_core.agents import gitx, models, rails, records
from agentctl_core.agents import handoff_render as render
from agentctl_core.agents.brief import derive
from agentctl_core.agents.send import clean_text
from agentctl_core.agents.start import start
from agentctl_core.agents.stop import kill
from agentctl_core.harness import registry
from agentctl_core.harness.turns import screen_page
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.paths import expand_user
from agentctl_core.model import ids
from agentctl_core.model.types import (
    Actor,
    Agent,
    Event,
    HandoffPreview,
    HandoffSpec,
    StartSpec,
    TranscriptSize,
    Turn,
)

CAP_NOTE, CAP_BRIEF, CAP_TRANSCRIPT = 4000, render.CAP_BRIEF, render.CAP_TRANSCRIPT
KEEP_DAYS = 14
ID_RE = r"ho-\d{6}-\d{6}-[0-9a-f]{4}"


def handoff_preview(ref: str | Agent, spec: HandoffSpec, *, actor: Actor) -> HandoffPreview:
    """What `handoff` would hand over. Nothing is written or started."""
    rec, target = _check(ref, spec, actor)
    brief, _, stats, source, warnings = _package(rec, spec, target, hid="")
    size = TranscriptSize(source=source, **stats) if stats else TranscriptSize()
    host = records.context().host
    ref, defaults = ids.ref(rec.host, rec.key), {**target, "host": host}
    return HandoffPreview(ref, registry.kinds(), (host,), defaults, brief, size, warnings)


def handoff(ref: str | Agent, spec: HandoffSpec, *, actor: Actor) -> Agent:
    """Write the package, start the new agent and link the two records."""
    rec, target = _check(ref, spec, actor)
    ctx = records.context()
    gitx.exclude(target["cwd"])
    hid = time.strftime("ho-%y%m%d-%H%M%S-", time.gmtime(ctx.clock.now())) + secrets.token_hex(2)
    brief, text, stats, _, _ = _package(rec, spec, target, hid=hid)
    directory = _write(rec, target, hid, {"BRIEF.md": brief, "transcript.md": text}, stats)
    prompt = render.prompt(
        rec,
        target["kind"],
        str(directory),
        stats={"turns": 0, "bytes": 0, **stats},
        git=gitx.state(target["cwd"]),
        note=clean_text(spec.note) if spec.note.strip() else "",
    )
    old_ref = ids.ref(rec.host, rec.key)
    args = (target["kind"], target["cwd"], actor, prompt)
    session = rec.tmux.session if rec.tmux else None  # tmux makes it anew when it is gone
    where = {"tmux_session": session, "successor_of": old_ref, "origin": "handoff"}
    where["tools"] = rec.tools  # a successor never gets more than its source
    try:
        new = start(StartSpec(*args, model=target["model"], **where))
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    new_ref = ids.ref(new.host, new.key)
    link = {"ref": old_ref, "sid": ids.sid(rec.host, rec.key), "id": hid, "kind": rec.kind}
    # its task is the source's, not the start of the handoff prompt
    task = {"task": rec.task} if rec.task else {}
    ctx.store.set_fields(new.key, {"handoff_from": link, **task}, source=actor.surface)
    link = {"ref": new_ref, "sid": ids.sid(new.host, new.key), "id": hid, "kind": new.kind}
    successors = (*records.fetch(rec).handoff_to, link)[-10:]
    ctx.store.set_fields(rec.key, {"handoff_to": successors}, source=actor.surface)
    # The new agent runs: a source that moved on or died meanwhile is no failure any more.
    if spec.mark_old:
        with contextlib.suppress(Refused):
            records.set_user_fields(old_ref, {"mark": spec.mark_old}, actor=actor)
    if spec.close_source:
        with contextlib.suppress(ActlError):
            kill(old_ref, actor=actor)
    data = {"key": rec.key, "to": new_ref, "id": hid, "kind": new.kind}
    journal("agent.handoff", data, old_ref, actor)
    return records.fetch(new)


def journal(event: str, data: dict[str, Any], scope: str, actor: Actor) -> None:
    ctx = records.context()
    data["surface"] = actor.surface
    data.update({"device": actor.device} if actor.device else {})
    entry = Event(event, data, scope=scope, origin=actor.surface, ts=iso(clock=ctx.clock))
    ctx.journal.append(entry)


def directory_of(rec: Agent, host: str | None, cwd: str | None) -> str:
    """The directory the successor of `rec` runs in, on this machine."""
    if host not in (None, records.context().host):
        raise Refused("unsupported", "other machines are planned")
    asked = cwd or rec.cwd
    path = expand_user(asked)
    if not os.path.isabs(path) or not os.path.isdir(path):
        raise Refused("bad_request", f"not a directory: {asked!r}")
    return os.path.realpath(path)


def _check(ref: str | Agent, spec: HandoffSpec, actor: Actor) -> tuple[Agent, dict[str, Any]]:
    """Everything that can be refused, before anything is written."""
    rec = records.fetch(ref)
    rails.check(actor, "handoff", rec, spec.expect_since)
    if rec.state == "dead" and not rec.session_id:
        raise Refused("dead", "the agent is dead and left no conversation")
    if len(spec.note) > CAP_NOTE:
        raise Refused("bad_request", f"note is longer than {CAP_NOTE} characters")
    if spec.mark_old not in (None, "done", "idle"):
        raise Refused("bad_request", "mark_old is done or idle")
    if spec.mark_old:
        rails.check(actor, "mark", rec)
    if spec.close_source and rec.state != "dead":
        rails.check(actor, "kill", rec)
    config = records.context().config
    kind = spec.kind or config.get("handoff.kind", "") or rec.kind
    registry.get(kind)
    model = spec.model or config.get("handoff.model", {}).get(kind)
    model = model or (rec.model if kind == rec.kind else None)
    cwd = directory_of(rec, spec.host, spec.cwd)
    return rec, {"kind": kind, "model": models.resolve(kind, model), "cwd": cwd}


def _read(rec: Agent) -> tuple[list[Turn], str, bool]:
    """(turns oldest first, their source, whether older ones were left unread)."""
    turns: list[Turn] = []
    source, before, size, omitted = "transcript", None, 0, False
    try:
        while size <= CAP_TRANSCRIPT:
            page = registry.get(rec.kind).transcript(rec, None, 200, before=before)
            older = [t for t in page.turns if t.id not in {x.id for x in turns}]
            turns[:0] = older
            size += sum(len(render.block(t).encode()) for t in older)
            source, omitted = page.source, page.truncated_before
            if not (omitted and older and page.first not in ("", before)):
                break
            before = page.first
    except (ActlError, OSError, ValueError):
        if turns:
            return turns, source, True
        source = "screen"
        with contextlib.suppress(NotFound):
            turns = list(screen_page(rec).turns)
    return turns, source, omitted


def _package(
    rec: Agent, spec: HandoffSpec, target: dict[str, Any], *, hid: str
) -> tuple[str, str, dict[str, int], str, tuple[str, ...]]:
    """(BRIEF.md, transcript.md or "", its stats or {}, the turns' source, warnings)."""
    turns, source, omitted = _read(rec)
    text, stats = "", {}
    if spec.transcript:
        cap = CAP_TRANSCRIPT
        text, stats = render.transcript_md(rec, turns, hid=hid, omitted=omitted, cap=cap)
    brief = render.brief_md(
        rec,
        derive(rec, turns),
        turns,
        target=target,
        git=gitx.state(target["cwd"]),
        note=spec.note.strip(),
        hid=hid,
        stats=stats,
        omitted=omitted,
    )
    waiting = rec.state in ("needs_permission", "waiting_input")
    warnings = (
        (source == "screen", "the conversation could not be read: only the screen, if any"),
        (omitted, "the oldest part of the conversation is left out"),
        (waiting, "the agent waits for an answer that was not given"),
    )
    return brief, text, stats, source, tuple(w for applies, w in warnings if applies)


def _write(
    rec: Agent, target: dict[str, Any], hid: str, texts: dict[str, str], stats: dict[str, int]
) -> Path:
    """<cwd>/.actl/handoff/<id>/, private to the owner; old packages beside it are pruned."""
    base = Path(target["cwd"])
    for part in (".actl", "handoff"):
        base /= part
        with contextlib.suppress(FileExistsError):
            base.mkdir(mode=0o700)
        if base.is_symlink() or not base.is_dir():  # a repository can carry a link
            raise Refused("bad_request", f"not a plain directory: {str(base)!r}")
    limit = records.context().clock.now() - KEEP_DAYS * 86400
    for old in base.iterdir():
        if re.fullmatch(ID_RE, old.name) and not old.is_symlink() and old.stat().st_mtime < limit:
            shutil.rmtree(old, ignore_errors=True)
    directory = base / hid
    directory.mkdir(mode=0o700)
    files = {name: text.encode("utf-8", "replace") for name, text in texts.items() if text}
    hashes = {
        n: {"bytes": len(d), "sha256": hashlib.sha256(d).hexdigest()} for n, d in files.items()
    }
    source = {"ref": ids.ref(rec.host, rec.key), "sid": ids.sid(rec.host, rec.key)}
    manifest = {"v": 1, "id": hid, "created": iso(clock=records.context().clock)}
    manifest["from"] = source | {"kind": rec.kind, "state": rec.state}
    manifest["to"] = {"kind": target["kind"], "model": target["model"]}
    manifest |= {"stats": stats, "files": hashes}
    files["handoff.json"] = json.dumps(manifest, indent=1).encode()
    for name, data in files.items():
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(directory / name, flags, 0o600), "wb") as handle:
            handle.write(data)
    return directory
