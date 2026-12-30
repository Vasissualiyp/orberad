"""Every way of starting passes start.admit once, after its checks: the start cap holds for all."""

import importlib

import pytest

from agentctl_core import agents
from agentctl_core.kernel.errors import RateLimited, Refused
from agentctl_core.model.types import Actor, DuplicateSpec, HandoffSpec, StartSpec

revive_mod = importlib.import_module("agentctl_core.agents.revive")
PERSON = Actor("cli", human=True)


@pytest.fixture
def agent(env, monkeypatch):
    monkeypatch.setattr(revive_mod, "boot_id", lambda: "boot-1")
    parent = env.start()
    return Actor("cli", human=False, agent=f"box1/{parent.key}")


def dead(env):
    rec = env.start()
    env.ctx.store.set_fields(rec.key, {"session_id": "s1"}, source="t")
    env.ctx.store.set_state(rec.key, "dead", source="watch", event="watch")
    return f"box1/{rec.key}"


WAYS = {
    "run": lambda env, who: agents.run(
        StartSpec("memory", str(env.project), who, prompt="hi"), timeout=1
    ),
    "duplicate": lambda env, who: agents.duplicate(
        f"box1/{env.start().key}", DuplicateSpec(), actor=who
    ),
    "handoff": lambda env, who: agents.handoff(f"box1/{env.start().key}", HandoffSpec(), actor=who),
    "revive": lambda env, who: agents.revive(dead(env), actor=who),
}


@pytest.mark.parametrize("way", sorted(WAYS))
def test_an_agents_fourth_start_in_a_minute_is_refused(env, agent, way) -> None:
    for _ in range(3):
        env.start(actor=agent)
    with pytest.raises(RateLimited):
        WAYS[way](env, agent)
    WAYS[way](env, PERSON)  # a person is never limited
    env.clock.advance(61)
    WAYS[way](env, agent)


def test_refused_starts_do_not_count(env, agent) -> None:
    for _ in range(3):
        with pytest.raises(Refused):
            env.start(actor=agent, cwd="/nonexistent/demo")
        with pytest.raises(Refused):
            agents.revive(f"box1/{env.start().key}", actor=agent)  # alive: refused
    for _ in range(3):
        env.start(actor=agent)
    with pytest.raises(RateLimited):
        env.start(actor=agent)
