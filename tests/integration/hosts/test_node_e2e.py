"""Two machines: this one, and another that has nothing but the node archive."""

import json
import time
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import node, setup
from agentctl_core.testing import fakessh
from agentctl_core.testing.agents import make_context

PERSON = {"surface": "cli", "human": True, "agent": None, "role": "owner"}


@pytest.fixture
def box2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tmux_server):
    config = tmp_path / "actl" / "config"
    config.mkdir(parents=True)
    (config / "config.toml").write_text('[[hosts]]\nname = "box2"\n')
    restore = records.use(make_context(tmp_path))
    home = tmp_path / "home2"
    remote_config = home / "actl" / "config"
    remote_config.mkdir(parents=True)
    socket = json.dumps(str(tmux_server.socket))
    (remote_config / "config.toml").write_text(
        f"[tmux]\nsocket = {socket}\n[harness.fake]\nwork_s = 0.05\n"
    )
    fakessh.install(tmp_path, monkeypatch, {"box2": home})
    yield home
    restore()


def call(op: str, **payload):
    return node.call("box2", op, {**payload, "actor": PERSON})


def wait_for(state: str, ref: str) -> None:
    deadline = time.monotonic() + 30
    while True:
        found = {r["key"]: r["state"] for r in call("dump")["records"]}
        now = found.get(ref.split("/")[1])
        if now == state:
            return
        assert time.monotonic() < deadline, f"{ref} is {now}, not {state}"
        time.sleep(0.05)


def test_two_machines_through_fake_ssh(box2: Path, tmp_path: Path) -> None:
    answer = setup.run(setup.plan("box2", work=tmp_path), yes=True)
    assert (box2 / answer["path"]).is_file()
    info = call("info")
    assert info["host"] == "box2" and info["tmux"]

    project = box2 / "app"
    project.mkdir()
    agent = call("start", spec={"kind": "fake", "cwd": str(project)})["agent"]
    ref = f"box2/{agent['key']}"
    assert agent["host"] == "box2"
    wait_for("idle", ref)
    call("act", action="send", ref=ref, args={"text": "hello there"})
    wait_for("done", ref)  # its hooks ran from the archive
    assert "hello there" in call("peek", ref=ref)["pane"]["text"]
    turns = call("transcript", ref=ref)["page"]["turns"]
    assert any("hello there" in turn["text"] for turn in turns)
    killed = call("act", action="kill", ref=ref, args={})["agent"]
    assert killed["state"] == "dead"
