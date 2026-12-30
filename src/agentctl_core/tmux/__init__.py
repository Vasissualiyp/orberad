"""Tmux: the program's own tmux server, its panes, key input and screen capture."""

from __future__ import annotations

from agentctl_core.tmux.panes import PaneInfo
from agentctl_core.tmux.server import TmuxServer, default_server, server_for

__all__ = ["PaneInfo", "TmuxServer", "default_server", "server_for"]
