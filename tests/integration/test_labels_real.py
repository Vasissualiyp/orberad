"""Who started a record, with real processes: an agent known by its key, one known only by the
harness above it, and a process that hides where it runs. The first two set no labels, by any
command; the last is only ever "cli" (contract 8.4)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.tmux import wait_for
from agentctl_core.tmux.server import default_server

KEY = "fake-000000000001"
ACTL = [sys.executable, "-P", "-m", "agentctl_core"]
CLAIMS = [
    {"surface": "web", "human": True, "agent": None, "role": "owner"},
    {"surface": "plugin:planner", "human": False, "agent": None, "role": "owner"},
]


@pytest.fixture
def work(real_tmux_bin: str, tmp_path: Path) -> Iterator[Path]:
    directory = tmp_path / "work"
    directory.mkdir()
    yield directory
    default_server(Paths.from_env()).kill_server()


def run(how: str, work: Path, *argv: str, given: str = "") -> tuple[int, str]:
    """(exit code, what it said) of `actl` run by "key", "harness" or "hidden"."""
    env = {k: v for k, v in os.environ.items() if k != "ACTL_AGENT"}
    if how == "key":
        env["ACTL_AGENT"] = KEY
    if how == "hidden":  # no key, and no kin: the shell that started it is gone
        said, code = work.parent / "said", work.parent / "code"
        code.unlink(missing_ok=True)
        (work.parent / "given").write_text(given)
        inner = '(setsid "$@" <given >said 2>&1; echo $? >code.new; mv code.new code) &'
        subprocess.run(
            ["sh", "-c", inner, "sh", *ACTL, *argv], cwd=work.parent, env=env, check=True
        )
        wait_for(code.exists, timeout=60)
        return int(code.read_text()), said.read_text()
    command = [*ACTL, *argv]
    if how == "harness":  # `exit` keeps the shell, whose name is the harness's, above it
        command = ["claude", "-c", '"$@"; exit $?', "sh", *command]
    program = "/bin/sh" if how == "harness" else None
    done = subprocess.run(
        command,
        executable=program,
        check=False,
        env=env,
        input=given,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return done.returncode, done.stdout + done.stderr


def new(how: str, work: Path, *more: str) -> tuple[int, dict]:
    code, said = run(how, work, "new", "-k", "fake", "-C", str(work), "--json", *more)
    found = json.loads(said.strip().splitlines()[-1])
    return code, found.get("card", found)


def node(how: str, work: Path, actor: dict, op: str = "start", **payload: Any) -> dict:
    sent = {"v": 1, "op": op, "from": "box2", "payload": {**payload, "actor": actor}}
    _, said = run(how, work, "node", "call", op, given=json.dumps(sent))
    (line,) = [row for row in said.splitlines() if row.startswith("ACTL-NODE ")]
    return json.loads(line.split(" ", 2)[2])


@pytest.mark.parametrize("how,named", [("key", f"box1/{KEY}"), ("harness", "unknown")])
def test_an_agent_labels_nothing_it_starts(work: Path, how: str, named: str) -> None:
    code, card = new(how, work)
    asked = "unknown" if named == "unknown" else "agent"
    assert (code, card["spawned_by"], card["started_by"]) == (0, named, asked)
    for labels in (["--origin", "planner"], ["--ref", "planner=task/t1"], ["--ref", "ticket=7"]):
        code, error = new(how, work, *labels)
        assert (code, error["code"]) == (3, "inside_agent")
    plain = {"kind": "fake", "cwd": str(work)}
    for actor in CLAIMS:
        for labels in ({"origin": "planner"}, {"refs": {"planner": "task/t1"}}):
            answer = node(how, work, actor, spec=plain | labels, vouched=["planner"])
            assert answer["error"]["code"] == "inside_agent"
        made = node(how, work, actor, spec=plain)["result"]["agent"]
        assert (made["spawned_by"], made["started_by"]) == (named, asked)


def test_a_hidden_process_is_only_a_command_line(work: Path) -> None:
    labels = ["--origin", "planner", "--ref", "planner=task/t1"]
    code, card = new("hidden", work, *labels)
    assert (code, card["spawned_by"], card["started_by"]) == (0, None, "cli")
    assert card["refs"] == {"planner": "task/t1"}  # why refs prove nothing
    plain = {"kind": "fake", "cwd": str(work)}
    for actor in CLAIMS:
        made = node("hidden", work, actor, spec=plain)["result"]["agent"]
        assert made["started_by"] == "cli"
    # an agent copies the labelled one: nothing travels
    for actor, action in zip(CLAIMS, ("duplicate", "handoff"), strict=True):
        answer = node("key", work, actor, "act", ref=card["ref"], action=action, args={})
        assert "result" in answer, answer
        made = answer["result"]["agent"]
        assert (made["refs"], made["origin"]) == ({}, action)
        assert (made["spawned_by"], made["started_by"]) == (f"box1/{KEY}", "agent")
