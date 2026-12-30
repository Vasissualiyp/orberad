"""Workspaces as a contributor: the hub's node operations and the watcher of its changes."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import NodeOp, Worker
from agentctl_core.workspaces import hub


class Workspaces:
    id = "core.workspaces"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        api.points.contribute("core.node_ops", NodeOp("workspaces.view", hub.node_view))
        api.points.contribute("core.node_ops", NodeOp("workspaces.write", hub.node_write))
        watcher = Worker("workspaces-watch", hub.watch, every=5.0, when="watched")
        api.points.contribute("core.workers", watcher)

        def ready(booted: Any) -> None:
            checks = booted.points.items("core.panel_types")
            hub.PANEL_CHECKS.update({p.type: p.check for p in checks if p.check})
            hub.publisher = booted.bus.publish

        api.on_ready(ready)
