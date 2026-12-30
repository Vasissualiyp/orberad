"""What the agent operations contribute to a server: the watcher."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import Worker
from agentctl_core.kernel.lazy import lazy

WATCH_S = 2.0


class AgentsCore:
    id = "core.agents"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        every = float(api.settings.get("agents.watch_s", WATCH_S) or WATCH_S)
        run = lazy("agentctl_core.agents.watch:run_pass")
        api.points.contribute("core.workers", Worker("agents.watch", run=run, every=every))
