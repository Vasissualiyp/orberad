"""`orberad` as separate processes, from a new agent to a dead one, on the real tmux."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from orberad.kernel.paths import Paths
from orberad.testing.tmux import wait_for
from orberad.tmux.server import default_server

# The test may itself run inside an agent, which may only end what it started. So every call
# is made as one and the same agent, whoever runs the tests.
CALLER = "fake-000000000001"


def orberad(*argv: str, expect: int = 0, **env: str) -> Any:
    """Run `orberad`; its JSON answer (on stderr for an error)."""
    done = subprocess.run(
        [sys.executable, "-P", "-m", "orberad", *argv, "--json"],
        env={**os.environ, "ORBERAD_AGENT": CALLER, **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == expect, f"{argv}: {done.returncode} {done.stdout} {done.stderr}"
    said = done.stdout if expect == 0 else done.stderr
    return json.loads(said.strip().splitlines()[-1])


@pytest.fixture
def work(real_tmux_bin: str, tmp_path: Path) -> Iterator[Path]:
    directory = tmp_path / "work"
    directory.mkdir()
    yield directory
    default_server(Paths.from_env()).kill_server()


def card(ref: str) -> dict:
    (found,) = [c for c in orberad("ls", "-a")["cards"] if c["ref"] == ref]
    return found


def test_new_ls_send_peek_kill(work: Path) -> None:
    made = orberad("new", "-k", "fake", "-C", str(work))["card"]
    ref = made["ref"]
    assert made["state"] == "idle" and made["spawned_by"] == f"box1/{CALLER}"
    assert [c["ref"] for c in orberad("ls")["cards"]] == [ref]
    wait_for(lambda: "fake>" in orberad("peek", ref)["text"])

    assert orberad("send", made["sid"], "hello")["sent"] is True
    wait_for(
        lambda: "reply: [orberad-message from=unknown hop=1/3]" in orberad("peek", ref)["text"]
    )
    assert "hello" in orberad("peek", ref)["text"]
    wait_for(lambda: card(ref)["state"] == "done")

    assert orberad("kill", ref, "--yes")["killed"] is True
    assert card(ref)["word"] == "dead" and orberad("ls")["cards"] == []
    assert orberad("peek", ref, expect=4)["code"] == "not_found"

    checks = orberad("doctor")["checks"]
    assert [c for c in checks if c["status"] == "fail"] == []


def test_exit_codes(work: Path) -> None:
    assert orberad("peek", "nobody", expect=4)["code"] == "not_found"
    ref = orberad("new", "-k", "fake", "-C", str(work))["card"]["ref"]
    refused = orberad("kill", ref, "--yes", expect=3, ORBERAD_AGENT="fake-000000000002")
    assert refused["code"] == "inside_agent" and card(ref)["state"] != "dead"
    assert orberad("kill", ref, expect=2)["code"] == "bad_request"  # no terminal to ask on


def test_pairing_is_refused_inside_an_agent() -> None:
    refused = orberad("web", "pair", expect=3)
    assert refused["code"] == "inside_agent"
