"""Tmux: the program's own tmux server, its panes, key input and screen capture."""

from __future__ import annotations

from orberad.tmux.panes import PaneInfo
from orberad.tmux.server import TmuxServer, default_server, server_for

__all__ = ["PaneInfo", "TmuxServer", "default_server", "server_for"]
