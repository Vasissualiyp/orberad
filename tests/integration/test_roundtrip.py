"""Start, send, look at and end a real agent process in a real tmux server, through hooks only."""

import json
import os
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.harness.fake import log
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Actor, Patch, StartSpec
from agentctl_core.testing.agents import wait_state
from agentctl_core.testing.tmux import wait_for

PERSON = Actor("cli", human=True)


@pytest.fixture
def context(real_tmux_bin, monkeypatch):
    monkeypatch.setattr(records, "_current", None)  # built from this test's environment
    ctx = records.context()
    yield ctx
    ctx.tmux().kill_server()


def journal(ctx) -> list[dict]:
    paths = sorted(ctx.paths.journal_dir.glob("*.jsonl"))
    return [json.loads(line) for path in paths for line in path.read_text().splitlines()]


def replied(key: str, output: str) -> bool:
    rec = agents.get(key)
    return rec.state == "done" and rec.last_output == output


def test_round_trip(context, tmp_path: Path) -> None:
    rec = agents.start(StartSpec(kind="fake", cwd=str(tmp_path), actor=PERSON))
    assert rec.tmux.socket.startswith(f"/tmp/actl-{os.getuid()}/")
    pane_env = Path(f"/proc/{rec.pid}/environ")
    if pane_env.exists():  # the pane's shell has exec-ed or started the agent with this environment
        wait_for(lambda: f"ACTL_AGENT={rec.key}".encode() in pane_env.read_bytes().split(b"\0"))
    wait_for(lambda: agents.get(rec.key).session_id)  # its SessionStart hook arrived
    assert agents.get(rec.key).state == "idle"

    agents.send(rec.key, "hello", actor=PERSON)
    wait_for(lambda: replied(rec.key, "reply: hello"))
    wait_for(lambda: "reply: hello" in agents.peek(rec.key, actor=PERSON).text)

    first, second = "a" * 300, "b" * 300
    agents.send(rec.key, f"{first}\n{second}", actor=PERSON)
    wait_for(lambda: agents.get(rec.key).last_output.startswith("reply: aaa"))
    wait_state(rec.key, "done")
    # one message, both lines: the record keeps 800 characters of the reply
    assert agents.get(rec.key).last_output == f"reply: {first}\n{second}"

    assert agents.kill(rec.key, actor=PERSON).state == "dead"
    wait_for(lambda: context.tmux().pane(rec.tmux.pane_id) is None)
    with pytest.raises(NotFound):
        agents.peek(rec.key, actor=PERSON)
    assert context.store.apply(rec.key, Patch("Stop", "done"), source="hook") is None
    assert agents.get(rec.key).state == "dead"

    events = [e for e in journal(context) if e["data"].get("key") == rec.key]
    names = [e["name"] for e in events]
    assert names[0] == "agent.added" and names.count("agent.sent") == 2
    moves = [e["data"]["to"] for e in events if "to" in e["data"]]
    assert moves == ["idle", "working", "done", "working", "done", "dead"]  # it starts idle
    assert events[-1]["data"]["to"] == "dead"


def test_a_first_prompt_is_worked_on(context, tmp_path: Path) -> None:
    (tmp_path / "json.py").write_text("raise SystemExit('taken from the project')")
    spec = StartSpec(kind="fake", cwd=str(tmp_path), actor=PERSON, prompt="first; $(touch x) `y`")
    rec = agents.start(spec)
    assert rec.state == "working"
    wait_for(lambda: replied(rec.key, "reply: first; $(touch x) `y`"))
    assert not (tmp_path / "x").exists()


def test_a_long_first_prompt_arrives_unchanged(context, tmp_path: Path) -> None:
    line = 'it\'s "quoted" $(touch x) `touch x` ${HOME} \\ ünï — 漢字; # %s\n'
    prompt = line * (60_000 // len(line.encode()) + 1) + "end;"
    assert len(prompt.encode()) > 60_000
    rec = agents.start(StartSpec(kind="fake", cwd=str(tmp_path), actor=PERSON, prompt=prompt))
    wait_state(rec.key, "done")
    first = log.read(f"{rec.run_dir}/fake.jsonl")[0][0].data
    assert (first["role"], first["text"]) == ("user", prompt)
    assert not (tmp_path / "x").exists()


def test_the_users_shell_is_not_involved(context, tmp_path: Path) -> None:
    shell = tmp_path / "shell"
    shell.write_text(f"#!/bin/sh\ntouch '{tmp_path}/used'\nexit 1\n")
    shell.chmod(0o755)
    server = context.tmux()
    server.new_window("keep", str(tmp_path), ["sleep", "60"], env={}, name="keep")
    server.run("set-option", "-g", "default-shell", str(shell))
    rec = agents.start(StartSpec(kind="fake", cwd=str(tmp_path), actor=PERSON, prompt="hi"))
    wait_for(lambda: replied(rec.key, "reply: hi"))
    # one argument alone is what tmux would hand to that shell
    alone = server.new_window("keep", str(tmp_path), ["cat"], env={}, name="alone")
    wait_for(lambda: server.pane(alone.pane_id).command == "cat")
    assert not (tmp_path / "used").exists()


def test_the_pane_process_is_the_agent_itself(context, tmp_path: Path) -> None:
    rec = agents.start(StartSpec(kind="fake", cwd=str(tmp_path), actor=PERSON))
    wait_for(lambda: agents.get(rec.key).session_id)
    command = Path(f"/proc/{rec.pid}/cmdline")
    if command.exists():
        assert b"agentctl_core.harness.fake.agent" in command.read_bytes().split(b"\0")
