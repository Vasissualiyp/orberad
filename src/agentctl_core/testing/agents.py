"""Fakes for tests of agent operations: a context in a temporary directory, a harness and a tmux
server that live in memory, and a wait for a record's state."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from agentctl_core.agents import records
from agentctl_core.harness import registry
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import NotFound, TmuxError
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.records import RecordStore
from agentctl_core.model.types import (
    Agent,
    Answer,
    Launch,
    LaunchSpec,
    PaneText,
    Patch,
    TurnPage,
)
from agentctl_core.testing import require_home
from agentctl_core.tmux.panes import PaneInfo
from agentctl_core.tmux.server import TmuxServer, default_server

HOST = "box1"


def make_context(
    tmp_path: Path, *, tmux: Any = None, clock: Clock | None = None
) -> records.Context:
    """A context under `tmp_path`; install it with `agents.records.use(ctx)`.

    `tmux` is one server object used for every call; without it the program's default server.
    """
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path / "actl")})
    paths.ensure()
    config = configuration.load(paths)
    clock = clock or SystemClock()
    journal = Journal(paths.journal_dir, clock=clock)
    store = RecordStore(paths, host=HOST, journal=journal, clock=clock)

    def server() -> TmuxServer:
        return tmux if tmux is not None else default_server(paths, config)

    return records.Context(paths, config, HOST, store, journal, clock, server)


class FakeTmux:
    """The parts of TmuxServer the agent operations use, without tmux."""

    def __init__(self, socket: Path = Path("actl-fake.sock")) -> None:
        self.socket = socket
        self.server_pid = 4000
        self.live: dict[str, PaneInfo] = {}
        self.windows: list[dict[str, Any]] = []
        self.sent: list[tuple[str, str]] = []
        self.killed: list[str] = []
        self.captures: list[dict[str, Any]] = []
        self.keys: list[tuple[str, ...]] = []  # the keys of each send_keys call
        self.screen = ""
        self.screens: dict[str, list[str]] = {}  # pane id -> screens to show, in order
        self._shown: dict[str, str] = {}
        self.fail: str | None = None  # raise TmuxError with this text from new_window

    def new_window(
        self, session: str, cwd: str, argv: Sequence[str], *, env: Mapping[str, str], name: str
    ) -> PaneInfo:
        if self.fail:
            raise TmuxError(self.fail)
        number = len(self.windows)
        self.windows.append(
            {"session": session, "cwd": cwd, "argv": tuple(argv), "env": dict(env), "name": name}
        )
        pane = PaneInfo(
            f"%{number}",
            self.server_pid,
            session,
            number,
            name,
            0,
            5000 + number,
            argv[0],
            cwd,
            0,
            False,
        )
        self.live[pane.pane_id] = pane
        return pane

    def sessions(self) -> list[str]:
        return list(dict.fromkeys(window["session"] for window in self.windows))

    def panes(self) -> list[PaneInfo]:
        return list(self.live.values())

    def pane(self, pane_id: str) -> PaneInfo | None:
        return self.live.get(pane_id)

    def capture(self, pane_id: str, *, lines: int = 200, ansi: bool = False) -> PaneText:
        self.captures.append({"pane_id": pane_id, "lines": lines, "ansi": ansi})
        if self.screens.get(pane_id):
            self._shown[pane_id] = self.screens[pane_id].pop(0)
        text = self._shown.get(pane_id, self.screen)
        return PaneText(text, ansi=ansi, pane_id=pane_id)

    def send_text(self, pane_id: str, text: str) -> None:
        self.sent.append((pane_id, text))

    def send_keys(self, pane_id: str, *keys: str) -> None:
        self.keys.append(keys)

    def kill_pane(self, pane_id: str) -> bool:
        self.killed.append(pane_id)
        return self.live.pop(pane_id, None) is not None


class InMemoryHarness:
    """A harness that records what it is asked to do. `script` maps a hook event to a patch."""

    def __init__(
        self,
        kind: str = "memory",
        *,
        files: Mapping[str, str] | None = None,
        script: Mapping[str, Patch] | None = None,
    ) -> None:
        self.id = kind
        self.label = "In memory"
        self.caps = frozenset({"hooks", "submit", "resume", "answer"})
        self.files = dict(files or {})
        self.script = dict(script or {})
        self.launches: list[LaunchSpec] = []
        self.submitted: list[tuple[str, str]] = []
        self.answers: list[tuple[str, Answer]] = []
        self.on_submit: Callable[[Agent, str], None] | None = None

    def launch(self, spec: LaunchSpec) -> Launch:
        self.launches.append(spec)
        argv = (self.id, "--key", spec.key)
        if spec.prompt:
            argv += ("--", spec.prompt)
        return Launch(argv=argv, files=dict(self.files))

    def on_hook(
        self, event: str, payload: Mapping[str, Any], rec: Agent | None = None
    ) -> Patch | None:
        patch = self.script.get(event)
        return None if patch is None else replace(patch)

    def scrape(self, pane: PaneText, rec: Agent | None = None) -> Patch | None:
        return None

    def transcript(
        self, rec: Agent, cursor: str | None = None, limit: int = 40, *, before: str | None = None
    ) -> TurnPage:
        raise NotFound("no transcript")

    def answer(self, rec: Agent, answer: Answer) -> None:
        self.answers.append((rec.key, answer))

    def submit(self, rec: Agent, text: str) -> None:
        self.submitted.append((rec.key, text))
        if self.on_submit:
            self.on_submit(rec, text)


def install_harness(harness: Any) -> Callable[[], None]:
    """Make `registry.get(harness.id)` return `harness`; returns a callable that undoes it."""
    original = registry.get

    def get(kind: str) -> Any:
        return harness if kind == harness.id else original(kind)

    registry.get = get

    def restore() -> None:
        registry.get = original

    return restore


def wait_state(ref: str, state: str, timeout: float = 10.0) -> Agent:
    """Poll the record until it is in `state`; fails with the state it was left in."""
    require_home()
    deadline = time.monotonic() + timeout
    while True:
        rec = records.get(ref)
        if rec.state == state:
            return rec
        if time.monotonic() >= deadline:
            raise AssertionError(f"{ref} is {rec.state!r}, not {state!r}, after {timeout} s")
        time.sleep(0.02)
