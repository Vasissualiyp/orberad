"""The fixture's history: two days of events, among them those of agents that are gone."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence

from agentctl_core.agents.stamp import STAMP
from agentctl_core.kernel.clock import iso
from agentctl_core.model.types import Agent, TimelineEvent

COUNT = 240
TITLES_GONE = ("Try the old parser", "Bisect the slow start")


def timeline(
    recs: Sequence[Agent],
    assign: Mapping[str, str],
    rng: random.Random,
    t0: float,
    sentence: Callable[[random.Random], str],
    *,
    pair: tuple[str, str],
) -> list[TimelineEvent]:
    """Oldest first, no two at the same time. `pair` are the refs of two agents that talk."""
    events = []
    step = 2 * 86400 / (COUNT + 1)
    for i in range(COUNT):
        rec = recs[i % len(recs)]
        ref = f"{rec.host}/{rec.key}"
        ts = t0 - 2 * 86400 + (i + 1) * step + rng.uniform(0, step / 2)
        kind = ("agent.started", "agent.state", "agent.sent", "agent.message")[i % 4]
        if kind == "agent.state":
            data = {"from": "working", "to": ("done", "waiting_input")[i % 8 // 4]}
        elif kind == "agent.started":
            data = {"kind": rec.kind}
        else:
            data = {"text": sentence(rng)}
        events.append(
            TimelineEvent(
                iso(ts),
                kind,
                ref=ref,
                host=rec.host,
                group=assign.get(ref),
                data=data,
                id=f"t-{i:04d}",
            )
        )
    events += _removed(t0)
    events += _messages(t0, assign, pair)
    return sorted(events, key=lambda e: e.ts)


def _removed(t0: float) -> list[TimelineEvent]:
    """Ten events each of two agents that no longer have a card."""
    states = ("working", "done", "working", "waiting_input", "working", "done", "idle", "working")
    events = []
    for n, ref in enumerate(("box1/claude-gone01", "box1/codex-gone02")):
        for i in range(10):
            ts = iso(t0 - 86400 + n * 3600 + i * 900 + 7 + n)
            if i == 0:
                kind, data = "agent.started", {"kind": ref.split("/")[1].split("-")[0]}
            elif i == 9:
                kind, data = "agent.removed", {"title": TITLES_GONE[n]}
            else:
                kind, data = "agent.state", {"to": states[i - 1]}
            event = TimelineEvent(ts, kind, ref=ref, host="box1", data=data, id=f"r-{n}{i}")
            events.append(event)
    return events


def _messages(t0: float, assign: Mapping[str, str], pair: tuple[str, str]) -> list[TimelineEvent]:
    """Messages between two agents in the last half hour: three from the first, one back."""
    one, other = pair
    sent = ((one, other, 25, 1), (one, other, 17, 1), (other, one, 11, 2), (one, other, 4, 1))
    events = []
    for n, (source, target, minutes, hop) in enumerate(sent):
        text = STAMP.format(ref=source, hop=hop)  # what the timeline keeps: the first line
        fields = {"text": text, "surface": "mcp", "from": source, "hop": hop}
        ts = iso(t0 - minutes * 60)
        group = assign.get(target)
        events.append(
            TimelineEvent(
                ts, "agent.sent", target, target.split("/")[0], group, fields, f"m-{n:04d}"
            )
        )
    return events
