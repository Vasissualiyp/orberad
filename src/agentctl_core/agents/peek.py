"""Look at an agent's terminal."""

from __future__ import annotations

from dataclasses import replace

from agentctl_core.agents import rails, records
from agentctl_core.kernel.errors import NotFound, TmuxError
from agentctl_core.model.types import Actor, Agent, PaneText
from agentctl_core.tmux.server import TmuxServer

MAX_LINES = 5000
COLS, ROWS = (20, 500), (5, 300)
REDRAW_S = 0.2  # a full-screen program repaints after its window changed size


def peek(
    ref: str | Agent,
    *,
    actor: Actor,
    lines: int = 200,
    ansi: bool = False,
    fit: tuple[int, int] | None = None,
) -> PaneText:
    """The agent's screen. With `fit` (cols, rows) its window is resized first where that
    disturbs nobody; the result says whether it was and why not."""
    rec = records.fetch(ref)
    rails.check(actor, "read", rec)
    server = records.server_of(rec)
    pane = records.pane_of(server, rec)
    if pane is None:
        raise NotFound("pane is gone")
    why = None if fit is None else _fit(rec, server, pane.pane_id, actor, fit)
    try:
        text = server.capture(pane.pane_id, lines=max(1, min(lines, MAX_LINES)), ansi=ansi)
        return text if why is None else replace(text, fit=not why, fit_why=why)
    except TmuxError:
        if records.pane_of(server, rec) is None:  # closed between the look-up and the capture
            raise NotFound("pane is gone") from None
        raise


def _fit(rec: Agent, server: TmuxServer, pane_id: str, actor: Actor, size: tuple[int, int]) -> str:
    """Resize the window; returns why it could not be done, else ""."""
    ctx = records.context()
    if actor.role != "owner":
        return "a viewer cannot resize the terminal"
    if rec.origin == "discovered" or server.socket != ctx.tmux().socket:
        return "the tmux server is not the program's own"
    cols, rows = (max(low, min(n, high)) for n, (low, high) in zip(size, (COLS, ROWS), strict=True))
    try:
        changed = server.resize(pane_id, cols, rows)
    except TmuxError as error:
        return str(error)
    if changed is None:
        return "a terminal is attached"
    if changed:
        ctx.clock.sleep(REDRAW_S)
    return ""
