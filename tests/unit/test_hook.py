import io
import json
import os
import subprocess
import sys
import threading

import pytest

from agentctl_core import hook
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.records import RecordStore
from agentctl_core.model.types import Agent, Patch
from agentctl_core.testing.agents import InMemoryHarness, install_harness

KEY = "memory-0a1b2c3d4e5f"
STOP = Patch("Stop", "done", {"last_output": "all good"})


@pytest.fixture
def store():
    paths = Paths.from_env()
    paths.ensure()
    store = RecordStore(paths, host="box1", journal=Journal(paths.journal_dir))
    store.create(Agent(key=KEY, host="box1", kind="memory", state="working"))
    return store


@pytest.fixture
def harness():
    harness = InMemoryHarness(script={"Stop": STOP})
    restore = install_harness(harness)
    yield harness
    restore()


def run(payload, *, argv=("memory", "Stop"), env=None) -> int:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    env = {**os.environ, "ACTL_AGENT": KEY} if env is None else env
    return hook.main(list(argv), io.StringIO(text), env)


def journal_lines() -> list[str]:
    directory = Paths.from_env().journal_dir
    return [line for path in directory.glob("*.jsonl") for line in path.read_text().splitlines()]


def test_stop_reaches_the_record(store, harness, capsys) -> None:
    assert run({}) == 0
    rec = store.get(KEY)
    assert (rec.state, rec.last_output, rec.source) == ("done", "all good", "hook")
    assert json.loads(journal_lines()[-1])["data"]["to"] == "done"
    assert capsys.readouterr() == ("", "")


def test_a_binary_stream_is_read(store, harness) -> None:
    env = {**os.environ, "ACTL_AGENT": KEY}
    stdin = io.TextIOWrapper(io.BytesIO(b'{"a": "\xff"}'))
    assert hook.main(["memory", "Stop"], stdin, env) == 0
    assert store.get(KEY).state == "done"


@pytest.mark.parametrize("key", [None, "", "../x", "memory-..", "MEMORY-1"])
def test_without_a_valid_key_nothing_happens(store, harness, key) -> None:
    env = {k: v for k, v in os.environ.items() if k != "ACTL_AGENT"}
    if key is not None:
        env["ACTL_AGENT"] = key
    assert run({}, env=env) == 0
    assert store.get(KEY).state == "working"


@pytest.mark.parametrize(
    "payload",
    ["", "nope", "[1]", '"text"', "null", json.dumps({"x": "y" * (1024 * 1024)})],
    ids=["empty", "text", "list", "string", "null", "too-big"],
)
def test_bad_input_is_ignored(store, harness, payload) -> None:
    assert run(payload) == 0
    assert store.get(KEY).state == "working"


@pytest.mark.parametrize("argv", [(), ("memory",), ("nothing", "Stop"), ("memory", "Other")])
def test_bad_arguments_and_unknown_events(store, harness, argv, capsys) -> None:
    assert run({}, argv=argv) == 0
    assert store.get(KEY).state == "working"
    assert capsys.readouterr() == ("", "")


def test_no_record_is_invented(harness) -> None:
    assert run({}) == 0
    assert list(Paths.from_env().records_dir.glob("*.json")) == []


def test_errors_are_swallowed_silently(store, harness, monkeypatch, capsys) -> None:
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(harness, "on_hook", broken)
    assert run({}) == 0
    assert capsys.readouterr() == ("", "")
    assert run({}, env={**os.environ, "ACTL_AGENT": KEY, "ACTL_LOG": "debug"}) == 0
    assert "boom" in capsys.readouterr().err


def test_the_watchdog_leaves_when_something_stalls(store, harness, monkeypatch) -> None:
    released = threading.Event()
    codes = []

    def leave(code):
        codes.append(code)
        released.set()

    def stall(*args, **kwargs):
        assert released.wait(10), "the watchdog never fired"

    monkeypatch.setattr(os, "_exit", leave)
    monkeypatch.setattr(harness, "on_hook", stall)
    env = {**os.environ, "ACTL_AGENT": KEY, "ACTL_HOOK_WATCHDOG_S": "0.05"}
    assert run({}, env=env) == 0
    assert codes == [0]


@pytest.mark.parametrize("value", ["", "x", "-1", "nan", "inf"])
def test_a_bad_watchdog_setting_falls_back(value) -> None:
    assert hook._watchdog_seconds({"ACTL_HOOK_WATCHDOG_S": value}) == 2.5


def test_an_agent_not_started_here_imports_nothing_heavy() -> None:
    env = {k: v for k, v in os.environ.items() if k != "ACTL_AGENT"}
    result = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "agentctl_core.hook", "fake", "Stop"],
        env=env,
        input="{}",
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert result.stdout == ""
    imported = {line.rsplit("|", 1)[-1].strip() for line in result.stderr.splitlines()}
    for area in ("agents", "tmux", "auth", "harness", "model", "kernel"):
        assert not [m for m in imported if m.startswith(f"agentctl_core.{area}")], area


def test_the_hook_stamps_its_process_start(store, harness) -> None:
    assert run({}) == 0
    boot, at = store.get(KEY).extra["hook_order"]
    assert (boot, at) == hook.process_order()  # one process: the same start time
    assert boot and at > 0


def test_without_proc_the_time_at_entry(monkeypatch) -> None:
    import builtins

    real = builtins.open

    def no_proc(path, *args, **kwargs):
        if str(path).startswith("/proc/"):
            raise FileNotFoundError(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", no_proc)
    boot, at = hook.process_order()
    assert boot == "clock" and at > 1_000_000_000


def test_a_late_hook_process_does_not_undo_a_newer_one(store) -> None:
    script = {"Stop": STOP, "PreToolUse": Patch("PreToolUse", "working", skip_if_working=True)}
    restore = install_harness(InMemoryHarness(script=script))
    try:
        assert run({}) == 0  # Stop, from this process
        boot, at = store.get(KEY).extra["hook_order"]
        store.apply(KEY, Patch("Stop", "done", order=(boot, at + 1.0)), source="hook")
        assert run({}, argv=("memory", "PreToolUse")) == 0  # started before that Stop
        assert store.get(KEY).state == "done"
    finally:
        restore()
