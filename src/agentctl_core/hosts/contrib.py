"""The contributor of the machines part: the ssh transport, and what plugins add to it. The
hourly sweep of dead records runs as a worker of groups, which forgets their entries."""

from __future__ import annotations

from typing import Any

from agentctl_core.hosts import node, transport


class Hosts:
    id = "core.hosts"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        api.points.contribute("core.transports", transport.SSH)

        def ready(booted: Any) -> None:
            transport.install(booted.points.items("core.transports"))
            node.register(booted.points.items("core.node_ops"))

        api.on_ready(ready)
