"""Agents on extra tmux sockets, read only: listed and captured, never typed into."""

from __future__ import annotations

import contextlib
import os
import stat
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentctl_core.agents import rails, records
from agentctl_core.harness import prompts, screen
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused, TmuxError
from agentctl_core.model.types import Agent, Permission
from agentctl_core.tmux.server import TmuxServer

if TYPE_CHECKING:
    from agentctl_core.agents.watch import SweepReport

CAPTURE_LINES = 60

_warned: set[str] = set()
_seen: dict[str, int] = {}  # key -> pane activity at the last capture


def sweep_extra(report: SweepReport) -> None:
    """A record for every harness pane of the configured sockets, with what its screen shows."""
    ctx = records.context()
    for path in ctx.config.get("discover.extra_sockets", []):
        if not _usable(path):
            if path not in _warned:
                _warned.add(path)
                log.get("discover").warning("skipping %s: not a tmux socket of this user", path)
            continue
        if Path(path) == Path(ctx.tmux().socket):
            continue
        server = TmuxServer(Path(path))
        try:
            for pane in server.panes():
                if kind := _kind(server, pane):
                    _note(server, pane, kind)
        except TmuxError as error:
            log.get("discover").debug("%s: %s", path, error)


def _usable(path: str) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return os.path.isabs(path) and stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()


def _kind(server: TmuxServer, pane: Any) -> str | None:
    command = pane.command.lstrip(".").removesuffix("-wrapped")
    if command in rails.HARNESSES:
        return command
    if command not in rails.SCRIPT_HOSTS:
        return None
    title = server.run("display-message", "-p", "-t", pane.pane_id, "#{pane_title}").lower()
    return next((kind for kind in rails.HARNESSES if kind in title), None)


def _note(server: TmuxServer, pane: Any, kind: str) -> None:
    ctx = records.context()
    key = f"{kind}-tmux{pane.server_pid}-{pane.pane_id[1:]}"
    rec = ctx.store.get(key)
    # a record that hooks report for (global hooks) knows better than its screen
    if rec is not None and (rec.state == "dead" or rec.transcript_path):
        return
    if rec is not None and _seen.get(key) == pane.activity:
        return
    text = server.capture(pane.pane_id, lines=CAPTURE_LINES).text
    _seen[key] = pane.activity
    now = iso(clock=ctx.clock)
    if rec is None:
        if ctx.store.tombstoned(key):
            return
        rec = ctx.store.create(
            Agent(
                key=key,
                host=ctx.host,
                kind=kind,
                origin="discovered",
                source="discover",
                tmux=pane.loc(server.socket),
                cwd=pane.cwd,
                project=Path(pane.cwd).name,
                started_at=now,
            )
        )
    state, fields = _read(kind, text, rec, ctx.clock.now())
    if state is None or (state == rec.state and fields.get("permission") == rec.permission):
        return
    with contextlib.suppress(Refused):  # someone else wrote meanwhile: read again next time
        ctx.store.set_state(
            key, state, source="discover", event="discover", fields=fields,
            expect_since=rec.state_since,
        )  # fmt: skip


def _read(kind: str, text: str, rec: Agent, now: float) -> tuple[str | None, dict[str, Any]]:
    """(state, fields) the screen shows, state None when it says nothing."""
    if found := prompts.problem(kind, text, rec, now):
        return found.state, dict(found.fields)
    if menu := screen.read_menu(text):
        asked = menu.title or "The agent shows a menu"
        permission = Permission(text=asked, options=prompts.permission_options(menu))
        return "needs_permission", {"permission": permission, "attention": asked}
    if screen.spinner(text, kind):
        return "working", {}
    if rec.state not in ("limited", "error") and screen.idle_prompt(text, kind):
        return "idle", {}
    return None, {}
