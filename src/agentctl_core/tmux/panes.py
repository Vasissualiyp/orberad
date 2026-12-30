"""Listing the panes of a tmux server."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agentctl_core.kernel.errors import TmuxError
from agentctl_core.model.types import TmuxLoc

if TYPE_CHECKING:
    from agentctl_core.tmux.server import TmuxServer

SEP = "<|>"
_FIELDS = (
    "pane_id",
    "pid",  # of the server
    "session_name",
    "window_index",
    "window_name",
    "pane_index",
    "pane_pid",
    "pane_current_command",
    "pane_current_path",
    "window_activity",
    "pane_dead",
)
FORMAT = SEP.join("#{" + name + "}" for name in _FIELDS)
_PANE_ID = re.compile(r"%\d+")


@dataclass(frozen=True)
class PaneInfo:
    pane_id: str
    server_pid: int
    session: str
    window: int
    window_name: str
    pane: int
    pane_pid: int
    command: str
    cwd: str
    activity: int
    dead: bool

    def loc(self, socket: Path) -> TmuxLoc:
        return TmuxLoc(
            socket=str(socket),
            server_pid=self.server_pid,
            pane_id=self.pane_id,
            session=self.session,
            window=self.window,
            window_name=self.window_name,
            pane=self.pane,
        )


def valid_id(pane_id: str) -> bool:
    return _PANE_ID.fullmatch(pane_id) is not None


def parse(text: str) -> list[PaneInfo]:
    """Panes of `list-panes -F FORMAT` output; lines that do not fit are skipped."""
    found = []
    for line in text.split("\n"):
        values = line.split(SEP)
        if len(values) != len(_FIELDS):
            continue
        pane_id, server, session, window, window_name, pane, pid, command, cwd, active, dead = (
            values
        )
        try:
            found.append(
                PaneInfo(
                    pane_id=pane_id,
                    server_pid=int(server),
                    session=session,
                    window=int(window),
                    window_name=window_name,
                    pane=int(pane),
                    pane_pid=int(pid),
                    command=command,
                    cwd=cwd,
                    activity=int(active),
                    dead=dead == "1",
                )
            )
        except ValueError:
            continue
    return found


def listing(server: TmuxServer) -> list[PaneInfo]:
    """Every pane of the server; none when no server runs."""
    from agentctl_core.tmux.server import no_server

    try:
        return parse(server.run("list-panes", "-a", "-F", FORMAT))
    except TmuxError as error:
        if no_server(error):
            return []
        raise
