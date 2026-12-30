"""Groups as a contributor: the hub's node operations and the plugins' grouping rules."""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from agentctl_core.agents import records
from agentctl_core.groups import hub, lineage, rules, store
from agentctl_core.hosts import fleet, sweep
from agentctl_core.kernel.contrib import NodeOp, Worker
from agentctl_core.kernel.errors import ActlError
from agentctl_core.model.types import HostRow

GC_EVERY_S = 120.0
REPLAY_EVERY_S = 30.0
SWEEP_GC_EVERY_S = 3600.0

log = logging.getLogger("actl.groups")


def whole_rows(rows: Sequence[HostRow]) -> tuple[HostRow, ...]:
    """The hosts whose agents are all in the fleet: not one that is never polled, and not one
    whose answer could not all be read. Nothing may be concluded from what those lack."""
    return tuple(r for r in rows if r.x.get("status") != "unpolled" and "bad" not in r.x)


def gc_pass(stop: threading.Event) -> None:
    """On the hub only: forget what long dead agents left in the registry."""
    try:
        ctx = records.context()
        if hub.hub() != ctx.host:
            return
        seen = fleet.snapshot(all=True)
        store.gc(replace(seen, hosts=whole_rows(seen.hosts)), now=ctx.clock.now())
    except ActlError as error:
        log.debug("groups gc: %s", error)


def replay_pass(stop: threading.Event) -> None:
    """Send the moves kept while the hub was away; `view` waits after a failed call."""
    try:
        if hub.pending():
            hub.view()
    except ActlError as error:
        log.debug("groups replay: %s", error)


def sweep_gc_pass(stop: threading.Event) -> None:
    """Delete this machine's long dead records, and their group entries at once."""
    try:
        lineage.forget(sweep.gc(now=records.context().clock.now()))
    except ActlError as error:
        log.debug("sweep: %s", error)


class Groups:
    id = "core.groups"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        api.points.contribute("core.node_ops", NodeOp("groups.view", hub.node_view))
        api.points.contribute("core.node_ops", NodeOp("groups.apply", hub.node_apply))
        api.points.contribute(
            "core.workers", Worker("groups-gc", gc_pass, every=GC_EVERY_S, when="watched")
        )
        api.points.contribute(
            "core.workers", Worker("groups-replay", replay_pass, every=REPLAY_EVERY_S)
        )
        api.points.contribute(
            "core.workers", Worker("sweep-gc", sweep_gc_pass, every=SWEEP_GC_EVERY_S)
        )
        api.on_ready(lambda booted: rules.install(booted.points.items("core.group_rules")))
