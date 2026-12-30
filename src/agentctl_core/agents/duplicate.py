"""A fresh agent with the parameters of another one."""

from __future__ import annotations

from agentctl_core.agents import models, rails, records
from agentctl_core.agents.handoff import directory_of, journal
from agentctl_core.agents.start import start
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent, DuplicateSpec, StartSpec

CAP_PROMPT = 4000


def duplicate(ref: str | Agent, spec: DuplicateSpec, *, actor: Actor) -> Agent:
    """Same harness, directory, model and tmux session. No conversation is copied."""
    rec = records.fetch(ref)
    rails.check(actor, "duplicate", rec, spec.expect_since)
    if spec.prompt and len(spec.prompt) > CAP_PROMPT:
        raise Refused("bad_request", f"the prompt is longer than {CAP_PROMPT} characters")
    if not (spec.cwd or rec.cwd):
        raise Refused("bad_request", "the agent has no directory")
    cwd = directory_of(rec, spec.host, spec.cwd)
    ctx = records.context()
    old_ref = ids.ref(rec.host, rec.key)
    new = start(
        StartSpec(
            rec.kind,
            cwd,
            actor,
            prompt=spec.prompt,
            model=models.resolve(rec.kind, spec.model or rec.model),
            name=spec.name or None,  # checked by start
            tmux_session=rec.tmux.session if rec.tmux else None,
            successor_of=None if spec.name else old_ref,
            origin="duplicate",
            tools=rec.tools,
        )
    )
    entry = {"ref": old_ref, "sid": ids.sid(rec.host, rec.key), "at": iso(clock=ctx.clock)}
    ctx.store.set_fields(new.key, {"duplicate_of": entry}, source=actor.surface)
    new_ref = ids.ref(new.host, new.key)
    data = {"key": rec.key, "to": new_ref, "kind": new.kind}
    journal("agent.duplicated", data, old_ref, actor)
    return records.fetch(new)
