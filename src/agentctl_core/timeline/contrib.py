"""The timeline as a contributor: its workers, node op, settings and command."""

from __future__ import annotations

import threading
from typing import Any

from agentctl_core.agents import records
from agentctl_core.kernel.contrib import CliCommand, NodeOp, SettingsSchema, Worker
from agentctl_core.timeline import node, retention

# By name: `timeline.query` itself is the package's function of that name.
from agentctl_core.timeline.query import PLUGIN_KINDS, derive_ctx, open_index

_INDEX_EVERY = 2.0
_RETENTION_EVERY = 3600.0


def _days(default: int, minimum: int = 1) -> dict[str, Any]:
    return {"type": "integer", "minimum": minimum, "default": default}


SETTINGS = {
    "type": "object",
    "properties": {
        **{f"retention_{name}": _days(days) for name, days in retention.DAYS.items()},
        "journal_days": _days(retention.JOURNAL_DAYS, 0),
        "wal": {"enum": ["auto", True, False], "default": "auto"},
    },
}


def index_pass(stop: threading.Event) -> None:
    """Read what the journal gained, going on at once while there is more."""
    index, ctx = open_index(), derive_ctx()
    journal_dir = records.context().paths.journal_dir
    while not stop.is_set():
        index.catch_up(journal_dir, ctx, budget_s=0.5)
        # Nothing read means another process is writing, or a file cannot be read.
        if not index.last_lines or not index.behind(journal_dir):
            return


def retention_pass(stop: threading.Event) -> None:
    ctx = records.context()
    values = retention.settings(ctx.paths, ctx.config)
    retention.run(open_index(), ctx.paths.journal_dir, values, ctx.clock.now())


class Timeline:
    id = "core.timeline"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        api.points.contribute("core.node_ops", NodeOp("journal", node.handle))
        api.points.contribute("core.workers", Worker("timeline-index", index_pass, _INDEX_EVERY))
        worker = Worker("timeline-retention", retention_pass, _RETENTION_EVERY)
        api.points.contribute("core.workers", worker)
        api.points.contribute("core.settings", SettingsSchema("timeline", "server", SETTINGS))
        command = CliCommand(
            "history",
            "what the agents did, from the journal",
            "agentctl_core.cli.history:Command",
            inside_agent="allow",
        )
        api.points.contribute("core.cli", command)

        def ready(booted: Any) -> None:
            PLUGIN_KINDS.clear()
            PLUGIN_KINDS.update((k.type, k) for k in booted.points.items("core.timeline_kinds"))

        api.on_ready(ready)
