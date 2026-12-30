"""A busy week: 50 000 events of 40 agents."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.kernel.clock import iso
from agentctl_core.testing.agents import make_context
from agentctl_core.timeline.derive import DeriveCtx
from agentctl_core.timeline.index import Index
from agentctl_core.timeline.lanes import build

pytestmark = pytest.mark.slow

START = 1_767_225_600.0  # 2026-01-01T00:00:00Z
END = START + 7 * 86400
EVENTS = 50_000
WORDS = ("working", "needs_permission", "working", "done", "idle")


def write_week(directory: Path) -> None:
    lines: dict[str, list[str]] = {}
    for n in range(EVENTS):
        ts = iso(START + n * (7 * 86400 / EVENTS))
        line = {"v": 1, "ts": ts, "scope": f"box1/fake-{n % 40}"}
        if n // 40 % 5:
            old, new = WORDS[n // 200 % 5], WORDS[(n // 200 + 1) % 5]
            line |= {"name": "agent.changed", "data": {"from": old, "to": new, "event": "Stop"}}
        else:
            line |= {"name": "agent.sent", "data": {"text": "go on", "surface": "web"}}
        lines.setdefault(ts[:10], []).append(json.dumps(line))
    for day, found in lines.items():
        (directory / f"{day}.jsonl").write_text("\n".join(found) + "\n")


def lanes(index: Index) -> dict:
    states, before = index.states(start=START, end=END)
    return build(states, before, index.marks(start=START, end=END), start=START, end=END, now=END)


def test_a_week_is_indexed_and_answered_quickly(tmp_path: Path) -> None:
    ctx = make_context(tmp_path)
    restore = records.use(ctx)
    try:
        directory, derive_ctx = ctx.paths.journal_dir, DeriveCtx("box1", {})
        write_week(directory)
        index = Index(tmp_path / "index.db")
        began = time.perf_counter()
        assert index.catch_up(directory, derive_ctx, budget_s=60) == EVENTS
        assert time.perf_counter() - began < 10

        # CPU time of this thread: the limits are about the work done, not about how busy the
        # machine is.
        def best(answer) -> float:
            times = []
            for _ in range(5):
                began = time.thread_time()
                answer()
                times.append(time.thread_time() - began)
            return min(times)

        assert best(lambda: index.events(start=START, end=END, limit=200)) < 0.05
        assert best(lambda: lanes(index)) < 0.2
        found = lanes(index)
        # the markers give way to their cap; the states keep the step that fits the week
        assert len(found["lanes"]) == 40 and found["res"] == 900 and found["mark_res"] > 900
        index.rebuild(directory, derive_ctx)
        assert lanes(index) == found
    finally:
        restore()
