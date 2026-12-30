"""Close an agent's pane and mark it dead."""

from __future__ import annotations

from agentctl_core.agents import rails, records
from agentctl_core.agents.revive import forget
from agentctl_core.model.types import Actor, Agent


def kill(ref: str | Agent, *, actor: Actor, expect_since: str | None = None) -> Agent:
    """A person, or the agent that started this one, ends it."""
    rec = records.fetch(ref)
    rails.check(actor, "kill", rec, expect_since)
    server = records.server_of(rec)
    pane = records.pane_of(server, rec)
    if pane is not None:  # a pane that is already gone still leaves a record to close
        server.kill_pane(pane.pane_id)
    dead = records.context().store.set_state(rec.key, "dead", source=actor.surface, event="kill")
    forget(rec.key)  # ended on purpose: not something to bring back after a reboot
    return dead
