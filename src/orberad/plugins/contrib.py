"""The built-in contributor of the plugin framework.

Registering imports nothing outside the standard library: the light boot of `orberad node call` and
`orberad mcp` uses it too.
"""

from __future__ import annotations

from typing import Any

from orberad.kernel.contrib import CliCommand, NodeOp
from orberad.kernel.lazy import lazy

# what `orberad plugin push` and the page ask of another machine
NODE_OPS = (("plugin.receive", "receive"), ("plugin.list", "listing"))


class PluginsCore:
    id = "core.plugins"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def __init__(self, manager: Any | None = None) -> None:
        """`manager` is the `core.plugins` service of the web (real or fixture), if there is one."""
        self.manager = manager

    def register(self, api: Any) -> None:
        command = CliCommand(
            "plugin",
            "install, enable and remove plugins",
            "orberad.cli.plugin:COMMAND",
            inside_agent="allow",
        )
        api.points.contribute("core.cli", command)
        for name, function in NODE_OPS:
            op = NodeOp(name, lazy(f"orberad.plugins.push:{function}"))
            api.points.contribute("core.node_ops", op)
        if self.manager is not None:
            api.services.provide("core.plugins", self.manager, version="1.0")
