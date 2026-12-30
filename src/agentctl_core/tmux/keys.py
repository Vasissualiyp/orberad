"""Typing into a pane."""

from __future__ import annotations

import contextlib
import uuid
from typing import TYPE_CHECKING

from agentctl_core.kernel.errors import TmuxError

if TYPE_CHECKING:
    from agentctl_core.tmux.server import TmuxServer

PASTE_OVER = 200  # characters; longer or multi-line text is pasted, not typed


def send_text(server: TmuxServer, pane_id: str, text: str) -> None:
    """Put text into the pane's input, without pressing Enter."""
    if not text:
        return
    if len(text) <= PASTE_OVER and "\n" not in text and "\r" not in text:
        server.run("send-keys", "-t", pane_id, "-l", "--", text)
        return
    # A bracketed paste reaches a TUI as one piece, so its newlines do not submit it.
    try:
        data = text.encode()
    except UnicodeEncodeError as error:
        raise TmuxError(f"text is not valid Unicode: {error.reason}") from None
    name = f"actl-{uuid.uuid4().hex}"
    server.run("load-buffer", "-b", name, "-", input=data)
    pasted = False
    try:
        server.run("paste-buffer", "-d", "-p", "-b", name, "-t", pane_id)
        pasted = True
    finally:
        if not pasted:
            with contextlib.suppress(TmuxError):
                server.run("delete-buffer", "-b", name)


def send_keys(server: TmuxServer, pane_id: str, *keys: str) -> None:
    """Press keys named as tmux names them: "Enter", "Escape", "C-c", "1"."""
    if keys:
        server.run("send-keys", "-t", pane_id, "--", *keys)
