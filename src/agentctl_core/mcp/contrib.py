"""Contributor core.mcp: the `mcp` command and the core tools."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import CliCommand
from agentctl_core.mcp import tools

HELP = "the MCP server of started agents (not for people)"


class Mcp:
    id = "core.mcp"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        command = CliCommand("mcp", HELP, "agentctl_core.mcp.cmd:Command", inside_agent="allow")
        api.points.contribute("core.cli", command)
        for tool in tools.CORE:
            api.points.contribute("core.mcp_tools", tool)
        api.on_ready(lambda booted: tools.install(booted.points.items("core.mcp_tools")))
