"""Reading a pane's screen and history."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from agentctl_core.kernel.text import strip_ansi
from agentctl_core.model.types import PaneText

if TYPE_CHECKING:
    from agentctl_core.tmux.server import TmuxServer

MAX_LINES = 5000
_SIZE = "#{pane_width} #{pane_height} #{alternate_on} #{cursor_x} #{cursor_y}"


def capture(server: TmuxServer, pane_id: str, *, lines: int = 200, ansi: bool = False) -> PaneText:
    """The visible rows and up to `lines` rows of history above them."""
    values = server.run("display-message", "-p", "-t", pane_id, _SIZE).split()
    numbers = [int(v) if v.isdigit() else None for v in values] if len(values) == 5 else [None] * 5
    cols, rows, alt, x, y = numbers
    args = ["capture-pane", "-p"]
    if ansi:
        args.append("-e")
    # -J joins wrapped shell lines. A full-screen program paints every row to the full
    # width, so there it would glue the whole screen into one line.
    if alt != 1:
        args.append("-J")
    history = max(0, min(int(lines), MAX_LINES))
    out = server.run(*args, "-t", pane_id, "-S", f"-{history}")
    return PaneText(
        text=_trim(out, ansi),
        cols=cols,
        rows=rows,
        alt=alt == 1,
        ansi=ansi,
        pane_id=pane_id,
        ts=time.time(),
        cursor=None if x is None or y is None else (x, y),
    )


def _trim(text: str, ansi: bool) -> str:
    rows = text.split("\n")
    while rows and not (strip_ansi(rows[-1]) if ansi else rows[-1]).strip():
        rows.pop()
    return "\n".join(rows)
