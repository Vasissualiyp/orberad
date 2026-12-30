"""Many more quiet agents, for looking at and measuring a large fleet."""

from __future__ import annotations

import random
from dataclasses import replace

from agentctl_core.kernel.clock import iso, parse
from agentctl_core.web.fixture import data

KINDS = ("claude", "codex", "opencode", "fake")
HOSTS = ("box1", "box2")
# The folders of the two groups, and one that no group takes.
FOLDERS = ("demo-project", "docs", "sample-app")
STATES = ("idle", "done", "idle", "done", "idle", "done", "working")
FIRST_NUMBER = 1000  # far above the numbers of agents that are started while it runs
SUB_EVERY = 5


def add(world: data.World, seed: int, t0: float, count: int) -> None:
    """`count` more agents, every fifth with a subagent of its own; the others stay as they are."""
    rng = random.Random(f"{seed} crowd")  # noqa: S311 - made-up data
    subagents = 0
    for i in range(count):
        kind, host = KINDS[i % len(KINDS)], HOSTS[i // 3 % len(HOSTS)]
        folder = FOLDERS[i % len(FOLDERS)]
        state = STATES[i % len(STATES)]
        parent = _put(world, rng, t0, (FIRST_NUMBER + i, kind, host, state, folder))
        if i % SUB_EVERY == SUB_EVERY - 1:
            number = FIRST_NUMBER + count + subagents
            subagents += 1
            _put(world, rng, t0, (number, kind, host, "done", folder), parent)


def _put(
    world: data.World, rng: random.Random, t0: float, row: tuple, parent: str | None = None
) -> str:
    number, kind, host, state, folder = row
    age = rng.uniform(60, 6 * 3600)
    rec = data._record(rng, t0, (number, kind, host, state, age, folder))
    if state == "done":
        rec = replace(rec, seen_at=iso(parse(rec.state_since) + 1))
    if parent:
        rec = replace(rec, parent=parent, spawned_by=f"{host}/{parent}")
    world.records[rec.key] = rec
    if folder in ("demo-project", "docs"):
        world.assign[data.ref_of(rec)] = f"g-{folder}"
    return rec.key
