"""The fake agent in a real tmux pane, typed into the way the program types."""

from __future__ import annotations

import time
from pathlib import Path

from agentctl_core.harness.claude.submit import submit_text
from agentctl_core.harness.fake import HARNESS
from agentctl_core.kernel.clock import SystemClock
from agentctl_core.testing.harness_contract import (
    HarnessContract,
    hook_calls,
    start_live,
    wait_for_hook,
    write_hook_script,
)
from agentctl_core.tmux.server import TmuxServer


class TestFakeLive(HarnessContract):
    harness = HARNESS
    live = True


def wait_until(predicate: object, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def test_submit(tmp_path: Path, tmux_socket: Path, real_tmux_bin: str) -> None:
    server = TmuxServer(tmux_socket, tmux_bin=real_tmux_bin)
    hook_argv, out = write_hook_script(tmp_path)
    spec = TestFakeLive().spec(tmp_path, hook_argv=hook_argv)
    pane = start_live(HARNESS, spec, server)
    wait_for_hook(out, "SessionStart")

    def prompts() -> list[str]:
        return [c["payload"]["prompt"] for c in hook_calls(out) if c["event"] == "UserPromptSubmit"]

    def replies() -> list[str]:
        calls = hook_calls(out)
        return [c["payload"]["last_assistant_message"] for c in calls if c["event"] == "Stop"]

    submit_text(server, pane, "hello", enters=1, clock=SystemClock())
    wait_until(lambda: replies() == ["reply: hello"])
    assert prompts() == ["hello"]
    wait_until(lambda: "reply: hello" in server.capture(pane).text)

    # Longer than a terminal line buffer, on two lines: one message all the same.
    long = "x" * 5000 + "\nsecond line ü"
    submit_text(server, pane, long, enters=1, clock=SystemClock())
    wait_until(lambda: len(replies()) == 2)
    assert prompts()[1] == long
