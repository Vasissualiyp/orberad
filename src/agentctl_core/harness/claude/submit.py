"""Typing a message into an agent's TUI so that it is sent as one message."""

from __future__ import annotations

from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import TmuxError
from agentctl_core.model.types import Agent
from agentctl_core.tmux import server as tmux

FIRST_PAUSE_S = 0.5
NEXT_PAUSE_S = 0.3

clock: Clock = SystemClock()  # replaced in tests


def submit_text(
    server: tmux.TmuxServer, pane_id: str, text: str, *, enters: int = 2, clock: Clock
) -> None:
    """Type or paste `text`, then press Enter.

    Claude Code can swallow the first Enter right after a paste, so it gets a second one; an Enter
    on an empty prompt does nothing.
    """
    server.send_text(pane_id, text)
    for number in range(enters):
        clock.sleep(FIRST_PAUSE_S if number == 0 else NEXT_PAUSE_S)
        server.send_keys(pane_id, "Enter")


def submit_to(rec: Agent, text: str, *, enters: int) -> None:
    """submit_text on the pane of a record."""
    if rec.tmux is None or not rec.tmux.pane_id:
        raise TmuxError("the agent has no pane")
    submit_text(tmux.server_for(rec), rec.tmux.pane_id, text, enters=enters, clock=clock)
