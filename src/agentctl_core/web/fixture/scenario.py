"""Time in the fixture: the queue of timed changes, the scaled clock and the scripted story."""

from __future__ import annotations

import heapq
import itertools
import logging
import random
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from agentctl_core.kernel.clock import iso
from agentctl_core.model.types import Agent, Option, Permission, Turn
from agentctl_core.web.fixture import transcripts
from agentctl_core.web.fixture.data import KEYS, LOCAL, SRC

if TYPE_CHECKING:
    from agentctl_core.web.fixture.backend import FixtureBackend

_LOG = logging.getLogger(__name__)
CHUNKS = 3
REPLY_AFTER = 2.0
CHUNK_EVERY = 0.5
MAX_STEPS = 10_000
NEW_AGENT = "claude-fx20"
FILLER_EVENT = "fixture.filler"
RENAMED = "documentation"


class ScaledClock:
    """Wall time since the start, times `speed`; `advance` jumps ahead."""

    def __init__(
        self, start: float, speed: float = 1.0, monotonic: Callable[[], float] = time.monotonic
    ) -> None:
        self._start, self._speed, self._real = start, speed, monotonic
        self._origin = monotonic()
        self._skip = 0.0

    def monotonic(self) -> float:
        return (self._real() - self._origin) * self._speed + self._skip

    def now(self) -> float:
        return self._start + self.monotonic()

    def sleep(self, s: float) -> None:
        time.sleep(max(s, 0.0) / self._speed)

    def advance(self, s: float) -> None:
        self._skip += s


class Schedule:
    """Changes waiting for their time; equal times keep the order they were added in."""

    def __init__(self) -> None:
        self._heap: list[tuple[float, int, str, Callable[[], None]]] = []
        self._order = itertools.count()

    def add(self, at: float, name: str, fn: Callable[[], None]) -> None:
        heapq.heappush(self._heap, (at, next(self._order), name, fn))

    def pop(self, until: float | None = None) -> tuple[float, str, Callable[[], None]] | None:
        """The earliest change due by `until` (any time when None)."""
        if not self._heap or (until is not None and self._heap[0][0] > until):
            return None
        at, _, name, fn = heapq.heappop(self._heap)
        return at, name, fn

    def __len__(self) -> int:
        return len(self._heap)


# (seconds after the start, name, method of the backend's script, arguments)
STORY: tuple[tuple[float, str, str, tuple], ...] = (
    (5.0, "stream.1", "say", ("stream", 0)),
    (7.0, "stream.2", "say", ("stream", 1)),
    (9.0, "stream.3", "say", ("stream", 2)),
    (12.0, "permission.ask", "ask", ("parent",)),
    (15.0, "agent.appears", "appear", ()),
    (20.0, "permission.granted", "resume", ("parent",)),
    (28.0, "permission.done", "finish", ("parent",)),
    (32.0, "host.down", "host", ("box2", False)),
    (44.0, "host.up", "host", ("box2", True)),
    (50.0, "group.renamed", "rename", ("g-docs", RENAMED)),
)


def plan(backend: FixtureBackend, rng: random.Random, t0: float) -> Schedule:
    """The story as a schedule. The seed moves each time by less than half a second."""
    schedule = Schedule()
    script = Script(backend)
    for at, name, method, args in STORY:
        step = getattr(script, method)
        schedule.add(t0 + at + rng.uniform(0, 0.4), name, lambda s=step, a=args: s(*a))
    return schedule


class Script:
    """The moves of the story. An agent a person has acted on is left alone."""

    def __init__(self, backend: FixtureBackend) -> None:
        self.backend = backend

    def _key(self, purpose: str) -> str | None:
        key = KEYS[purpose]
        rec = self.backend.world.records.get(key)
        if rec is None or rec.state == "dead" or key in self.backend.touched:
            return None
        return key

    def say(self, purpose: str, chunk: int) -> None:
        key = self._key(purpose)
        if key is not None:
            self.backend.reply(key, "reading the tests, then adding up the rows", chunk)

    def ask(self, purpose: str) -> None:
        key = self._key(purpose)
        if key is not None:
            self.backend.ask_permission(key, "Run `npm test` in demo-project?")

    def resume(self, purpose: str) -> None:
        key = self._key(purpose)
        if key is not None:
            self.backend.change(key, "working", event="PermissionGranted")

    def finish(self, purpose: str) -> None:
        key = self._key(purpose)
        if key is not None:
            self.backend.change(key, "done", event="Stop")

    def appear(self) -> None:
        self.backend.appear(NEW_AGENT)

    def host(self, name: str, up: bool) -> None:
        if name not in self.backend.held_hosts:
            self.backend.set_host(name, up)

    def rename(self, gid: str, name: str) -> None:
        self.backend.rename_group(gid, name)


class Timing:
    """Mixed into FixtureBackend: the moving of time, and what happens as it passes."""

    def now(self) -> float:
        return self.clock.now()

    def stamp(self) -> str:
        return iso(self.clock.now())

    def step(self, seconds: float = 0.0, steps: int = 0) -> list[str]:
        """Move time forward by `seconds`, then make `steps` single changes; returns their names."""
        applied: list[str] = []
        with self.lock:
            target = self.clock.now() + seconds
            self._apply_due(target, applied)
            self.clock.advance(max(0.0, target - self.clock.now()))
            for _ in range(min(steps, MAX_STEPS)):
                item = self.schedule.pop()
                if item is None:
                    applied.append(self._filler())
                else:
                    self._apply(item, applied)
        self.flush()
        return applied

    def tick(self) -> list[str]:
        """Apply what is due by now (the real clock)."""
        applied: list[str] = []
        with self.lock:
            self._apply_due(self.clock.now(), applied)
        self.flush()
        return applied

    def _apply_due(self, until: float, applied: list[str]) -> None:
        while (item := self.schedule.pop(until)) is not None:
            self._apply(item, applied)

    def _apply(self, item: tuple, applied: list[str]) -> None:
        at, name, fn = item
        self.clock.advance(max(0.0, at - self.clock.now()))
        fn()
        applied.append(name)

    def _filler(self) -> str:
        """An event that changes a card a little, so that any number of frames can be had."""
        # Only a main agent: a subagent is left out of the usual list.
        live = [r for r in self.world.records.values() if r.state != "dead" and r.parent is None]
        working = [r for r in live if r.state == "working"] or live
        self.clock.advance(0.001)
        # Card changes reach a browser gathered into one frame; this one is a frame of its own.
        self.emit(FILLER_EVENT, {})
        if working:
            self.change(working[0].key, event="filler")
        else:
            self.bump()
            self.emit("group.changed", {"rev": self.groups_rev})
        return "filler"

    def start_ticking(self, every: float = 0.2) -> None:
        """Apply due changes on a daemon thread until `close`."""
        if self._ticker is not None:
            return
        stop = self._ticker = threading.Event()

        def run() -> None:
            while not stop.wait(every):
                try:
                    self.tick()
                except Exception:
                    _LOG.exception("fixture scenario step failed")

        threading.Thread(target=run, name="fixture-clock", daemon=True).start()

    def close(self) -> None:
        if self._ticker is not None:
            self._ticker.set()
            self._ticker = None

    # -- runs of an agent

    def new_run(self, key: str) -> int:
        """Anything still scheduled for the agent's earlier run is dropped."""
        self.touched.add(key)
        self._runs[key] = self._runs.get(key, 0) + 1
        return self._runs[key]

    def later(self, delay: float, name: str, key: str, run: int, fn: Callable[[], Any]) -> None:
        def due() -> None:
            if self._runs.get(key) == run and key in self.world.records:
                fn()

        self.schedule.add(self.clock.now() + delay, f"{name}:{key}", due)

    def answer_later(self, key: str, text: str) -> None:
        """`reply: <text>` in three pieces, two virtual seconds from now, then done."""
        run = self.new_run(key)
        for chunk in range(CHUNKS):
            delay = REPLY_AFTER + chunk * CHUNK_EVERY
            self.later(
                delay, f"reply.{chunk + 1}", key, run, lambda c=chunk: self.reply(key, text, c)
            )

    def reply(self, key: str, text: str, chunk: int) -> None:
        """Show the reply up to piece `chunk`; the last piece ends the turn."""
        if self.world.records[key].state == "dead":
            return
        full = f"reply: {text}"
        size = -(-len(full) // CHUNKS)
        rows = self.rows[key]
        # The turn of this run is found by its number, so that later turns do not move it.
        ident = f"r{self._runs.get(key, 0)}-{key}"
        old = next((t for t in reversed(rows.turns) if t.id == ident), None)
        shown = full[: size * (chunk + 1)][: transcripts.TEXT_CAP]
        if old is None:
            old = Turn(ident, len(rows.turns) + 1, self.stamp(), "assistant")
        self._put(key, replace(old, text=shown))
        done = chunk == CHUNKS - 1
        self.change(key, "done" if done else "working", event="transcript", last_output=shown[:800])

    def ask_permission(self, key: str, prompt: str) -> None:
        options = tuple(
            Option(n, label, label)
            for n, label in enumerate(("Yes", "Yes, and don't ask again", "No"), 1)
        )
        self.change(
            key,
            "needs_permission",
            event="PermissionRequest",
            permission=Permission(prompt, options),
            attention=prompt,
        )
        self.add_turn(key, "event", prompt, marker="permission_pending", options=options)

    def appear(self, key: str) -> None:
        now = self.stamp()
        self.add(
            Agent(
                key=key,
                host=LOCAL,
                kind="claude",
                state="working",
                state_since=now,
                source="fixture",
                cwd=f"{SRC}/sample-app",
                project="sample-app",
                task="Add a health check",
                started_at=now,
                last_event_at=now,
            )
        )
        self.add_turn(key, "user", "Add a health check")

    def set_host(self, name: str, up: bool) -> None:
        self.host_up[name] = up
        self.host_since[name] = self.clock.now()
        self.bump()
        self.emit("host.up" if up else "host.down", {"host": name})

    def rename_group(self, gid: str, name: str) -> None:
        group = self.world.groups.get(gid)
        if group is None:
            return
        self.world.groups[gid] = replace(group, name=name)
        self.groups_rev += 1
        self.bump()
        self.emit("group.changed", {"rev": self.groups_rev})
