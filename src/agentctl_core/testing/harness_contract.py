"""Tests every harness must pass.

Subclass it in a test module, with a name pytest collects, and set `harness`:

    class TestMyContract(HarnessContract):
        harness = MyHarness()

`live = True` adds a test that starts the agent on a real tmux server and waits for its
SessionStart hook; it needs the `tmux_socket` and `real_tmux_bin` fixtures.
"""

from __future__ import annotations

import copy
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar

import pytest

from agentctl_core.agents.start import write_launch
from agentctl_core.harness.base import CAPS, Harness
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import (
    STATES,
    STORE_FIELDS,
    USER_FIELDS,
    Agent,
    Answer,
    Launch,
    LaunchSpec,
    PaneText,
    Patch,
)

HOOK_EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PermissionRequest",
    "Notification",
    "Stop",
    "StopFailure",
    "SessionEnd",
)

_DEEP: Any = []
for _ in range(2000):
    _DEEP = [_DEEP]

_NAMES = (
    "session_id",
    "transcript_path",
    "cwd",
    "prompt",
    "message",
    "notification_type",
    "tool_name",
    "tool_input",
    "error",
    "error_details",
    "last_assistant_message",
    "source",
    "reason",
)

GARBAGE: tuple[Any, ...] = (
    None,
    7,
    "text",
    [],
    ["a"],
    {},
    {name: None for name in _NAMES},
    {name: 7 for name in _NAMES},
    {name: ["x", {"y": None}] for name in _NAMES},
    {name: {"questions": "no"} for name in _NAMES},
    {name: _DEEP for name in _NAMES},
    {name: "x" * 200_000 for name in _NAMES},
    {name: "\x00\ud800" for name in _NAMES},
    {"tool_name": "AskUserQuestion", "tool_input": {"questions": [None]}},
    {"tool_name": "AskUserQuestion", "tool_input": {"questions": [{"options": 3}]}},
    {"tool_name": "AskUserQuestion", "tool_input": {"questions": {"0": 1}}},
)

PLAUSIBLE: tuple[dict[str, Any], ...] = (
    {"session_id": "abc", "transcript_path": "/nonexistent/t.jsonl", "cwd": "/srv/demo"},
    {"prompt": "do it"},
    {"tool_name": "Bash", "tool_input": {"command": "true"}},
    {"tool_name": "AskUserQuestion", "tool_input": {"questions": [{"question": "Which?"}]}},
    {"message": "Claude needs your permission to use Bash"},
    {"last_assistant_message": "done"},
    {"error": "rate_limit"},
    {"error": "unknown", "error_details": "login expired"},
    {"reason": "exit"},
)

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _record(kind: str, state: str) -> Agent:
    return Agent(key=f"{kind}-0123456789ab", host="box1", kind=kind, state=state)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    return [s for item in value for s in _strings(item)] if isinstance(value, list) else []


class HarnessContract:
    """Base class of the contract tests."""

    harness: ClassVar[Harness]
    live: ClassVar[bool] = False
    events: ClassVar[tuple[str, ...]] = HOOK_EVENTS

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls.live:
            cls.test_live_session_start = _live_session_start

    def spec(self, run_dir: Path, **changes: Any) -> LaunchSpec:
        kind = self.harness.id
        values: dict[str, Any] = {
            "key": f"{kind}-0123456789ab",
            "ref": f"box1/{kind}-0123456789ab",
            "kind": kind,
            "cwd": str(run_dir),
            "run_dir": str(run_dir),
            "hook_argv": ("/opt/some place/python", "-m", "marker.hook"),
        }
        return LaunchSpec(**{**values, **changes})

    def patches(self) -> list[Patch]:
        """Everything on_hook answers to the garbage and the plausible payloads."""
        kind = self.harness.id
        records = [None, *(_record(kind, state) for state in STATES)]
        found = []
        for event in self.events:
            for payload in (*GARBAGE, *PLAUSIBLE):
                for rec in records:
                    patch = self.harness.on_hook(event, payload, rec)
                    assert patch is None or isinstance(patch, Patch)
                    if patch is not None:
                        found.append(patch)
        return found

    def test_declares_itself(self) -> None:
        assert re.fullmatch(r"[a-z][a-z0-9_]{0,15}", self.harness.id)
        assert self.harness.label
        assert self.harness.caps <= CAPS

    @pytest.mark.parametrize(
        "changes",
        [
            {},
            {"prompt": "-v; $(true)\nsecond 'line'", "model": "some-model"},
            {"resume": "0123-4567", "args": ("--flag",), "env": {"A": "b"}},
        ],
    )
    def test_launch_is_pure_and_safe(
        self, changes: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        spec = self.spec(run_dir, **changes)
        before = copy.deepcopy(spec)

        def no_process(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("launch started a process")

        monkeypatch.setattr(subprocess, "Popen", no_process)
        launch = self.harness.launch(spec)
        assert isinstance(launch, Launch)
        assert launch == self.harness.launch(spec)
        assert spec == before
        assert list(run_dir.iterdir()) == []
        assert launch.argv and launch.argv[0]
        assert all(isinstance(a, str) and "\x00" not in a for a in launch.argv)
        for name in launch.files:
            path = PurePosixPath(name)
            assert name and not path.is_absolute() and ".." not in path.parts
        assert all(_ENV_NAME.fullmatch(name) for name in launch.env)

    def test_hooks_use_the_given_command(self, tmp_path: Path) -> None:
        if "hooks" not in self.harness.caps:
            pytest.skip("no hooks")
        spec = self.spec(tmp_path)
        launch = self.harness.launch(spec)
        strings = list(launch.argv)
        for content in launch.files.values():
            try:
                strings += _strings(json.loads(content))
            except ValueError:
                strings.append(content)
        joined = shlex.join(spec.hook_argv)
        listed = json.dumps(list(spec.hook_argv))
        assert any(joined in s or listed in s for s in strings)

    def test_on_hook_accepts_anything(self) -> None:
        assert self.patches(), "no event produced a patch"

    def test_on_hook_never_sets_protected_fields(self) -> None:
        protected = set(USER_FIELDS) | set(STORE_FIELDS)
        for patch in self.patches():
            assert not protected & set(patch.fields)
            assert patch.state is None or patch.state in STATES

    def test_unknown_events_give_none(self) -> None:
        for event in ("NoSuchEvent", "", "stop", "__class__"):
            for payload in PLAUSIBLE:
                assert self.harness.on_hook(event, payload, None) is None

    def test_scrape_accepts_anything(self) -> None:
        for text in ("", "1. Yes\n2. No", "\x1b[31m" * 100):
            patch = self.harness.scrape(PaneText(text=text), None)
            assert patch is None or isinstance(patch, Patch)

    def test_missing_caps_are_refused(self) -> None:
        rec = _record(self.harness.id, "idle")
        if "submit" not in self.harness.caps:
            with pytest.raises(Refused) as refused:
                self.harness.submit(rec, "hello")
            assert refused.value.code == "unsupported"
        if "answer" not in self.harness.caps:
            with pytest.raises(Refused) as refused:
                self.harness.answer(rec, Answer(choice="1"))
            assert refused.value.code == "unsupported"


# A hook command that only appends what it was called with to a file.
_HOOK_SCRIPT = """\
import json, sys
out, kind, event = sys.argv[1:4]
payload = json.load(sys.stdin)
with open(out, "a") as handle:
    handle.write(json.dumps({"kind": kind, "event": event, "payload": payload}) + "\\n")
"""


def write_hook_script(directory: Path) -> tuple[tuple[str, ...], Path]:
    """(hook_argv, file the calls are appended to)."""
    script = directory / "record_hook.py"
    script.write_text(_HOOK_SCRIPT)
    out = directory / "hooks.jsonl"
    return (sys.executable, str(script), str(out)), out


def hook_calls(out: Path) -> list[dict[str, Any]]:
    if not out.exists():
        return []
    return [json.loads(line) for line in out.read_text().split("\n")[:-1]]


def wait_for_hook(out: Path, event: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        for call in hook_calls(out):
            if call["event"] == event:
                return call
        assert time.monotonic() < deadline, f"no {event} hook within {timeout} s"
        time.sleep(0.05)


def start_live(harness: Harness, spec: LaunchSpec, server: Any) -> str:
    """Start the harness's agent in a window of `server`; returns the pane id."""
    launch = harness.launch(spec)
    command = write_launch(Path(spec.run_dir), launch)
    env = {"ACTL_AGENT": spec.key, **spec.env, **launch.env}
    window = launch.window_name or harness.id
    pane = server.new_window("actl-contract", spec.cwd, command, env=env, name=window)
    return pane.pane_id


def _live_session_start(
    self: HarnessContract, tmp_path: Path, tmux_socket: Path, real_tmux_bin: str
) -> None:
    from agentctl_core.tmux.server import TmuxServer

    run_dir = tmp_path / "run"
    run_dir.mkdir(mode=0o700)
    hook_argv, out = write_hook_script(tmp_path)
    spec = self.spec(run_dir, hook_argv=hook_argv)
    start_live(self.harness, spec, TmuxServer(tmux_socket, tmux_bin=real_tmux_bin))
    call = wait_for_hook(out, "SessionStart")
    assert call["kind"] in (self.harness.id, "claude")
    assert call["payload"]["session_id"]
