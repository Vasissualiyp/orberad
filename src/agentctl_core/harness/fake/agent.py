"""The fake agent: a terminal program that behaves like a coding agent, without a model.

It reads messages from its terminal, replies "reply: <message>" and runs the hook command with
Claude Code shaped payloads. Scripted messages: /slow N, /stream N, /ask Question?|A|B (or
/ask followed by the JSON list of an AskUserQuestion call's questions), /perm TOOL [input JSON],
/limit, /fail, /exit, /crash, /tool NAME JSON (calls a tool of the MCP server given with --mcp).
"""

from __future__ import annotations

import argparse
import codecs
import contextlib
import hashlib
import json
import math
import os
import re
import signal
import subprocess
import sys
import termios
import time
import uuid
from collections import deque
from collections.abc import Iterator
from typing import Any

from agentctl_core.harness.fake import log, mcpclient
from agentctl_core.kernel import clock

PASTE_START = "\x1b[200~"
PASTE_END = "\x1b[201~"
PROMPT = "fake> "
HOOK_TIMEOUT_S = 2
TOOL_EVERY_S = 0.5
CHUNK_EVERY_S = 0.2
TOOL_TEXT_CAP = 2000


STAMPED = re.compile(r"^\[actl-message [^\]\n]{1,200}\]\n")  # the line agents.stamp puts first


class Messages:
    """Splits terminal input into messages: a line, where a bracketed paste may span lines."""

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._pending = ""  # input not looked at yet
        self._parts: list[str] = []  # the message being collected
        self._pasting = False

    def feed(self, data: bytes) -> list[str]:
        self._pending += self._decoder.decode(data)
        done: list[str] = []
        while True:
            marker = PASTE_END if self._pasting else PASTE_START
            at = self._pending.find(marker)
            newline = -1 if self._pasting else self._pending.find("\n")
            if newline >= 0 and (at < 0 or newline < at):
                self._parts.append(self._pending[:newline])
                self._pending = self._pending[newline + 1 :]
                done.append("".join(self._parts).rstrip("\r"))
                self._parts = []
            elif at >= 0:
                chunk = self._pending[:at]
                self._parts.append(chunk.replace("\r", "\n") if self._pasting else chunk)
                self._pending = self._pending[at + len(marker) :]
                self._pasting = not self._pasting
            else:
                return done


def read_messages(descriptor: int) -> Iterator[str]:
    messages, ready = Messages(), deque()
    while True:
        while ready:
            yield ready.popleft()
        data = os.read(descriptor, 4096)
        if not data:
            return
        ready.extend(messages.feed(data))


def long_lines(descriptor: int) -> None:
    """Leave canonical mode, which cuts lines at 4 KB; keep echo, but not of escape sequences."""
    with contextlib.suppress(termios.error):
        mode = termios.tcgetattr(descriptor)
        mode[3] &= ~(termios.ICANON | getattr(termios, "ECHOCTL", 0))
        mode[6][termios.VMIN], mode[6][termios.VTIME] = 1, 0
        termios.tcsetattr(descriptor, termios.TCSANOW, mode)


def say(line: str, end: str = "\n") -> None:
    print(line, end=end, flush=True)


def _number(word: str, default: float, most: float) -> float:
    try:
        value = float(word)
    except ValueError:
        return default
    return default if math.isnan(value) else min(max(value, 0.0), most)


class FakeAgent:
    def __init__(self, options: argparse.Namespace) -> None:
        self.key = options.key
        self.hook = json.loads(options.hook)
        self.log = options.log
        self.work_s = options.work_s
        self.mcp = json.loads(options.mcp) if options.mcp else None
        if options.seed is None:
            session = uuid.uuid4()
        else:
            digest = hashlib.sha256(f"fake-{options.seed}".encode()).digest()
            session = uuid.UUID(bytes=digest[:16], version=4)
        self.session_id = str(session)
        self.turns = 0
        self.input = read_messages(sys.stdin.fileno())

    def emit(self, event: str, **payload: Any) -> None:
        payload = {
            "session_id": self.session_id,
            "transcript_path": self.log,
            "cwd": os.getcwd(),
            "hook_event_name": event,
            **payload,
        }
        # A failing hook never stops the agent.
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            subprocess.run(
                [*self.hook, "fake", event],
                input=json.dumps(payload).encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=HOOK_TIMEOUT_S,
                check=False,
            )

    def row(self, role: str, body: str, *, final: bool = True, turn: str = "") -> str:
        if not turn:
            self.turns += 1
            turn = f"t{self.turns}"
        with contextlib.suppress(OSError):
            log.append(
                self.log,
                {"id": turn, "ts": clock.iso(), "role": role, "text": body, "final": final},
            )
        return turn

    def finish(self, reply: str) -> None:
        self.row("assistant", reply)
        say(reply)
        self.emit("Stop", last_assistant_message=reply)

    def next_line(self) -> str:
        for line in self.input:
            if line.strip():
                return line.strip()
            say(PROMPT, end="")
        sys.exit(0)

    def start(self, prompt: str | None) -> None:
        say("\x1b[?2004h", end="")  # ask the terminal for bracketed paste
        with contextlib.suppress(OSError):
            os.close(os.open(self.log, os.O_WRONLY | os.O_CREAT, 0o600))
        say(f"fake agent {self.key}")
        self.emit("SessionStart", source="startup")
        if prompt and prompt.strip():
            say(PROMPT + prompt)
            self.handle(prompt)
        say(PROMPT, end="")
        for line in self.input:
            if line.strip():
                self.handle(line)
            say(PROMPT, end="")

    def handle(self, message: str) -> None:
        self.emit("UserPromptSubmit", prompt=message)
        self.row("user", message)
        body = STAMPED.sub("", message, count=1)  # another agent's message: its words follow
        word, _, rest = body.strip().partition(" ")
        script = getattr(self, "do_" + word[1:], None) if word.startswith("/") else None
        if script is None:
            time.sleep(self.work_s)
            self.finish(f"reply: {message}")
        else:
            script(message, rest.strip())

    def do_slow(self, message: str, rest: str) -> None:
        until = time.monotonic() + _number(rest, 1.0, 3600.0)
        while (left := until - time.monotonic()) > 0:
            self.emit("PreToolUse", tool_name="Bash", tool_input={"command": "sleep"})
            time.sleep(min(TOOL_EVERY_S, left))
        self.finish(f"reply: {message}")

    def do_stream(self, message: str, rest: str) -> None:
        reply = f"reply: {message}"
        count = max(1, int(_number(rest, 1.0, 100.0)))
        turn = ""
        for number in range(1, count + 1):
            upto = len(reply) * number // count
            say(reply[len(reply) * (number - 1) // count : upto], end="")
            turn = self.row("assistant", reply[:upto], final=number == count, turn=turn)
            if number < count:
                time.sleep(CHUNK_EVERY_S)
        say("")
        self.emit("Stop", last_assistant_message=reply)

    def do_ask(self, message: str, rest: str) -> None:
        if rest.startswith("["):
            try:
                questions = json.loads(rest)
            except (ValueError, RecursionError):
                questions = None
            if not isinstance(questions, list) or not all(isinstance(q, dict) for q in questions):
                return self.finish("ask error: not a list of questions")
        else:
            question, *labels = [part.strip() for part in rest.split("|")]
            questions = [{"question": question, "options": [{"label": label} for label in labels]}]
        ask = {"tool_name": "AskUserQuestion", "tool_input": {"questions": questions}}
        self.emit("PreToolUse", **ask)
        for one in questions:
            labels = [str(option.get("label", "")) for option in one.get("options") or []]
            say(str(one.get("question", "")))
            say("  ".join(f"{n}. {label}" for n, label in enumerate(labels, 1)))
        answers = [self.next_line() for _ in questions]  # one line for each part
        self.emit("PostToolUse", **ask)
        self.finish(f"answer: {'; '.join(answers)}")

    def do_perm(self, message: str, rest: str) -> None:
        """/perm TOOL, or /perm TOOL {input}: the second asks as a PermissionRequest hook does."""
        name, _, raw = rest.partition(" ")
        if raw.lstrip().startswith("{"):
            try:
                tool_input = json.loads(raw)
            except ValueError:
                tool_input = None
            self.emit("PermissionRequest", tool_name=name, tool_input=tool_input)
        else:
            text = f"Claude needs your permission to use {rest or 'Bash'}"
            self.emit("Notification", message=text)
        say("1. Yes  2. Yes, always  3. No")
        while (choice := self.next_line()) not in ("1", "2", "3"):
            say(PROMPT, end="")
        self.finish(f"permission: {choice}")

    def do_limit(self, message: str, rest: str) -> None:
        say("usage limit reached")
        self.emit("StopFailure", error="rate_limit")

    def do_fail(self, message: str, rest: str) -> None:
        say("fake failure")
        self.emit("StopFailure", error="unknown", error_details="fake failure")

    def do_tool(self, message: str, rest: str) -> None:
        name, _, raw = rest.partition(" ")
        try:
            arguments = json.loads(raw.strip() or "{}")
        except (ValueError, RecursionError):
            arguments = None
        if not isinstance(arguments, dict):
            self.finish("tool error: the arguments are not a JSON object")
        elif not self.mcp:
            self.finish("tool error: no MCP server")
        else:
            result = mcpclient.call(self.mcp, name, arguments)
            content = result.get("content") or [{}]
            text = str(content[0].get("text", ""))[:TOOL_TEXT_CAP]
            self.finish(f"tool {name}: {text}")

    def do_exit(self, message: str, rest: str) -> None:
        self.emit("SessionEnd", reason="exit")
        sys.exit(0)

    def do_crash(self, message: str, rest: str) -> None:
        sys.exit(3)


def parse_args(argv: list[str]) -> argparse.Namespace:
    argv = list(argv)
    prompt = None
    # Taken out by hand: argparse refuses a value that starts with "-".
    if "--prompt" in argv[:-1]:
        at = argv.index("--prompt")
        prompt = argv[at + 1]
        del argv[at : at + 2]
    parser = argparse.ArgumentParser(prog="fake-agent", allow_abbrev=False)
    parser.add_argument("--key", required=True)
    parser.add_argument("--hook", required=True, help="the hook command as a JSON list")
    parser.add_argument("--log", required=True)
    parser.add_argument("--work-s", type=float, default=0.2)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--mcp", help="an MCP server definition as a JSON object")
    options = parser.parse_args(argv)
    options.prompt = prompt
    return options


def main(argv: list[str] | None = None) -> int:
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: os._exit(0))
    options = parse_args(sys.argv[1:] if argv is None else argv)
    if os.isatty(sys.stdin.fileno()):
        long_lines(sys.stdin.fileno())
    FakeAgent(options).start(options.prompt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
