"""The cap on starts by agents: at most LIMIT a minute per calling agent, on every way to start
one. A person is never limited. The count is kept in one file of the state directory, so that
every process of this machine shares it; the machine that starts the agent keeps the count."""

from __future__ import annotations

import math

from agentctl_core.agents import records
from agentctl_core.kernel.errors import RateLimited
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Actor

LIMIT = 3
WINDOW_S = 60.0
FILE = "startcap.json"


def take(actor: Actor) -> None:
    """Count one start for the calling agent, or raise RateLimited with the seconds to wait."""
    if actor.agent is None:
        return
    ctx = records.context()
    now = ctx.clock.now()

    def count(data: dict) -> dict:
        starts = data.get("starts")
        recent = {}
        for agent, times in starts.items() if isinstance(starts, dict) else ():
            # forget the agents whose minute is over; a clock set back forgets at most a minute
            fits = lambda t: type(t) is float and abs(t - now) < WINDOW_S  # noqa: E731
            kept = [t for t in times if fits(t)] if isinstance(times, list) else []
            if kept:
                recent[agent] = kept
        mine = recent.get(actor.agent, [])
        if len(mine) >= LIMIT:
            raise RateLimited(max(1, math.ceil(min(mine) + WINDOW_S - now)))
        return {"starts": recent | {actor.agent: [*mine, float(now)]}}

    JsonStore(ctx.paths.state_dir / FILE, clock=ctx.clock).update(count)
