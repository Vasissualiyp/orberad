"""`actl` run as a person runs it, beside the exposure and setup-mode tests.

The tests may themselves run inside an agent, which `actl` would see among the parents of the
process. So a person's command is started through a shim that looks no further than ACTL_AGENT.
"""

from __future__ import annotations

import base64
import hmac
import inspect
import json
import os
import struct
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from agentctl_core.kernel.paths import Paths

SHIM = (
    "import sys\n"
    "from agentctl_core.agents import rails\n"
    "rails._under_harness = lambda pid, proc: False\n"
    "from agentctl_core.entry import main\n"
    "sys.exit(main(sys.argv[1:]))\n"
)


def totp_code(secret: str, at: float) -> str:
    """RFC 6238 with the usual parameters, written out so the program is not its own judge."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", int(at // 30)), "sha1").digest()
    start = mac[-1] & 15
    number = struct.unpack(">I", mac[start : start + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


class Person:
    def __init__(self) -> None:
        self.started: list[subprocess.Popen] = []

    def command(self, *argv: str) -> list[str]:
        return [sys.executable, "-P", "-c", SHIM, *argv]

    def start(self, *argv: str, **env: str) -> subprocess.Popen:
        process = subprocess.Popen(
            self.command(*argv),
            env={**os.environ, **env},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.started.append(process)
        return process

    def run(self, *argv: str, **env: str) -> subprocess.CompletedProcess:
        process = self.start(*argv, **env)
        out, err = process.communicate(timeout=60)
        return subprocess.CompletedProcess(argv, process.returncode, out, err)

    def add_password(self, password: str) -> str:
        """`actl web login add password --totp` as a person does it; returns the secret."""
        process = self.start("web", "login", "add", "password", "--totp", "--password-stdin")
        assert process.stdin and process.stdout
        process.stdin.write(password + "\n")
        process.stdin.flush()
        secret = ""
        for line in process.stdout:
            if "type the secret:" in line:
                secret = line.partition("type the secret:")[2].strip().replace(" ", "")
                break
        assert secret, "no secret was shown"
        process.stdin.write(totp_code(secret, time.time()) + "\n")
        process.stdin.close()
        rest = process.stdout.read()
        assert process.wait(30) == 0, rest
        return secret


@pytest.fixture
def person() -> Iterator[Person]:
    found = Person()
    yield found
    for process in found.started:
        if process.poll() is None:
            process.kill()
            process.wait(10)


@pytest.fixture
def configure() -> Callable[[str], Paths]:
    def write(text: str) -> Paths:
        paths = Paths.from_env()
        paths.config_dir.mkdir(parents=True, exist_ok=True)
        paths.config_file.write_text(text)
        return paths

    return write


@pytest.fixture
def needs() -> Callable[..., None]:
    """Skip while a piece another module provides is still only declared."""

    def check(*functions: Any) -> None:
        for function in functions:
            if 'NotImplementedError("planned' in inspect.getsource(function):
                pytest.skip(f"{function.__qualname__} is only declared so far")

    return check


@pytest.fixture
def state_text() -> Callable[[], str]:
    """Everything this program wrote under its state directory, and nothing else."""

    def read() -> str:
        found = []
        for path in Paths.from_env().state_dir.rglob("*"):
            if path.is_file():
                found.append(path.read_text(errors="replace"))
        return json.dumps(found)

    return read
