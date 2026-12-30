"""The fake agent program as a process, and what the fake harness makes of its hooks."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentctl_core.harness.fake import HARNESS, log
from agentctl_core.harness.fake.agent import Messages
from agentctl_core.model.types import LaunchSpec, Option
from agentctl_core.testing.harness_contract import hook_calls, write_hook_script


class Running:
    def __init__(self, tmp_path: Path, hook_argv: tuple, out: Path, *extra: str) -> None:
        spec = LaunchSpec(
            key="fake-0123456789ab",
            ref="box1/fake-0123456789ab",
            kind="fake",
            cwd=str(tmp_path),
            run_dir=str(tmp_path),
            hook_argv=hook_argv,
            settings={"work_s": 0},
        )
        self.out, self.log = out, str(tmp_path / "fake.jsonl")
        self.printed = ""
        self.process = subprocess.Popen(
            [*HARNESS.launch(spec).argv, *extra],
            cwd=tmp_path,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        while data := os.read(self.process.stdout.fileno(), 4096):
            self.printed += data.decode()

    def type(self, text: str) -> None:
        self.process.stdin.write(text.encode())
        self.process.stdin.flush()

    def finish(self) -> int:
        self.process.stdin.close()
        code = self.process.wait(timeout=20)
        self.reader.join(5)
        return code

    def events(self) -> list[str]:
        return [call["event"] for call in hook_calls(self.out)]

    def payloads(self, event: str) -> list[dict]:
        return [c["payload"] for c in hook_calls(self.out) if c["event"] == event]

    def turns(self) -> list[dict]:
        return [row.data for row in log.read(self.log)[0]]


def wait_until(predicate: object, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


@pytest.fixture
def start(tmp_path: Path) -> Iterator:
    started: list[Running] = []

    def make(*extra: str, hook_argv: tuple | None = None) -> Running:
        argv, out = write_hook_script(tmp_path)
        running = Running(tmp_path, hook_argv or argv, out, *extra)
        started.append(running)
        return running

    yield make
    for running in started:
        if running.process.poll() is None:
            running.process.kill()
            running.process.wait()


def test_start(start) -> None:
    agent = start("--seed", "7")
    assert agent.finish() == 0
    assert "fake agent fake-0123456789ab" in agent.printed and "fake> " in agent.printed
    assert agent.printed.startswith("\x1b[?2004h")
    [payload] = agent.payloads("SessionStart")
    assert payload["source"] == "startup"
    assert payload["transcript_path"] == agent.log
    assert payload["cwd"].endswith(Path(agent.log).parent.name)
    assert hook_calls(agent.out)[0]["kind"] == "fake"
    second = start("--seed", "7")
    second.finish()
    assert second.payloads("SessionStart")[-1]["session_id"] == payload["session_id"]


def test_message(start) -> None:
    agent = start()
    agent.type("hello\n\n")
    assert agent.finish() == 0
    assert agent.events() == ["SessionStart", "UserPromptSubmit", "Stop"]
    assert agent.payloads("UserPromptSubmit")[0]["prompt"] == "hello"
    assert agent.payloads("Stop")[0]["last_assistant_message"] == "reply: hello"
    assert "reply: hello\n" in agent.printed
    assert [(t["role"], t["text"]) for t in agent.turns()] == [
        ("user", "hello"),
        ("assistant", "reply: hello"),
    ]


def test_prompt_argument_may_start_with_a_dash(start) -> None:
    agent = start("--prompt", "-do it")
    agent.finish()
    assert agent.payloads("Stop")[0]["last_assistant_message"] == "reply: -do it"


def test_bracketed_paste_is_one_message(start) -> None:
    agent = start()
    agent.type("\x1b[200~first\nsecond\x1b[201~\n")
    agent.finish()
    assert [p["prompt"] for p in agent.payloads("UserPromptSubmit")] == ["first\nsecond"]


@pytest.mark.parametrize("size", [1, 3, 1000])
def test_splitting_input(size: int) -> None:
    data = "ü\x1b[200~a\rb\nc\x1b[201~ tail\nnext\r\nrest".encode()
    messages = Messages()
    found = []
    for at in range(0, len(data), size):
        found += messages.feed(data[at : at + size])
    assert found == ["üa\nb\nc tail", "next"]


def test_slow(start) -> None:
    agent = start()
    agent.type("/slow 1\n")
    agent.finish()
    assert agent.events().count("PreToolUse") == 2
    assert agent.payloads("Stop")[0]["last_assistant_message"] == "reply: /slow 1"


def test_stream(start) -> None:
    agent = start()
    agent.type("/stream 3\n")
    agent.finish()
    rows = [row for row in agent.turns() if row["role"] == "assistant"]
    assert len(rows) == 3 and len({row["id"] for row in rows}) == 1
    assert [row["final"] for row in rows] == [False, False, True]
    assert rows[-1]["text"] == "reply: /stream 3"
    assert "reply: /stream 3\n" in agent.printed


def test_ask(start) -> None:
    agent = start()
    agent.type("/ask Which colour?|red|blue\n\nblue\n")
    agent.finish()
    assert agent.events()[2:] == ["PreToolUse", "PostToolUse", "Stop"]
    assert agent.payloads("Stop")[0]["last_assistant_message"] == "answer: blue"
    patch = HARNESS.on_hook("PreToolUse", agent.payloads("PreToolUse")[0])
    assert patch.state == "waiting_input"
    [part] = patch.fields["question"].parts
    assert patch.fields["question"].kind == "fake"
    assert (part.key, part.text) == ("q0", "Which colour?")
    assert part.options == (Option(1, "red"), Option(2, "blue"))


def test_a_question_of_several_parts_is_recorded_as_claude_records_it(start) -> None:
    asked = [
        {
            "question": "Which colour?",
            "header": "Colour",
            "options": [
                {"label": "red", "description": "warm"},
                {"label": "blue", "description": "cold"},
            ],
        },
        {
            "question": "Which sizes?",
            "multiSelect": True,
            "options": [{"label": "S"}, {"label": "M"}, {"label": "L"}],
        },
    ]
    agent = start()
    agent.type(f"/ask {json.dumps(asked)}\nblue\nS, L\n")
    agent.finish()
    assert agent.payloads("Stop")[0]["last_assistant_message"] == "answer: blue; S, L"
    question = HARNESS.on_hook("PreToolUse", agent.payloads("PreToolUse")[0]).fields["question"]
    assert question.kind == "fake"
    colour, sizes = question.parts
    assert (colour.key, colour.title, colour.multi, sizes.key, sizes.multi) == (
        "q0",
        "Colour",
        False,
        "q1",
        True,
    )
    assert colour.options[0] == Option(1, "red", description="warm")


def test_a_broken_question_list_is_said(start) -> None:
    agent = start()
    agent.type("/ask [1, 2]\n")
    agent.finish()
    assert (
        agent.payloads("Stop")[0]["last_assistant_message"] == "ask error: not a list of questions"
    )


def test_permission(start) -> None:
    agent = start()
    agent.type("/perm Bash\nmaybe\n2\n")
    agent.finish()
    assert agent.payloads("Stop")[0]["last_assistant_message"] == "permission: 2"
    assert "1. Yes  2. Yes, always  3. No" in agent.printed
    patch = HARNESS.on_hook("Notification", agent.payloads("Notification")[0])
    assert patch.state == "needs_permission"
    permission = patch.fields["permission"]
    assert permission.text == "Claude needs your permission to use Bash"
    assert [(o.n, o.label) for o in permission.options] == [
        (1, "Yes"),
        (2, "Yes, always"),
        (3, "No"),
    ]


def test_limit_and_fail(start) -> None:
    agent = start()
    agent.type("/limit\n/fail\n")
    agent.finish()
    limit, fail = agent.payloads("StopFailure")
    assert HARNESS.on_hook("StopFailure", limit).state == "limited"
    patch = HARNESS.on_hook("StopFailure", fail)
    assert (patch.state, fail["error_details"]) == ("error", "fake failure")
    assert "Stop" not in agent.events()


def test_exit(start) -> None:
    agent = start()
    agent.type("/exit\n")
    assert agent.process.wait(timeout=20) == 0
    assert agent.events()[-1] == "SessionEnd"


def test_crash(start) -> None:
    agent = start()
    agent.type("/crash\n")
    assert agent.process.wait(timeout=20) == 3
    assert "SessionEnd" not in agent.events()


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_signals_end_it_quietly(start, number: int) -> None:
    agent = start()
    wait_until(lambda: "fake> " in agent.printed)
    agent.process.send_signal(number)
    assert agent.process.wait(timeout=20) == 0
    assert agent.events() == ["SessionStart"]


def test_a_hanging_hook_is_cut(start) -> None:
    agent = start(hook_argv=(sys.executable, "-c", "import time; time.sleep(60)"))
    agent.type("hello\n")
    began = time.monotonic()
    assert agent.finish() == 0
    assert "reply: hello" in agent.printed
    assert 4 < time.monotonic() - began < 15


@pytest.mark.parametrize("hook", [["/nonexistent/hook"], [sys.executable, "-c", "exit(1)"]])
def test_a_failing_hook_is_ignored(start, hook: list) -> None:
    agent = start(hook_argv=tuple(hook))
    agent.type("hello\n")
    assert agent.finish() == 0
    assert "reply: hello" in agent.printed
    assert json.dumps(agent.turns()[-1]["text"]) == '"reply: hello"'


def test_question_text_is_capped_and_writable() -> None:
    call = {"question": "q\ud800" + "q" * 900, "options": [{"label": "l" * 900}]}
    payload = {"tool_name": "AskUserQuestion", "tool_input": {"questions": [call]}}
    [part] = HARNESS.on_hook("PreToolUse", payload).fields["question"].parts
    assert (len(part.text), len(part.options[0].label)) == (500, 200)
    part.text.encode("utf-8")
