"""History of two machines: the second is reached through a fake ssh and runs the node archive,
with no server of its own."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import setup
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.types import Event
from agentctl_core.testing import fakessh, web
from agentctl_core.testing.agents import make_context
from agentctl_core.timeline import groupmap, remote
from agentctl_core.web.realbackend import AgentsBackend
from agentctl_core.web.routes.contrib import ApiRoutes


class Backend(AgentsBackend):
    def subscribe(self, fn):
        return lambda: None


def change(home: Path, ref: str, to: str, ago: float) -> None:
    journal = Journal(Paths.from_env({"ACTL_HOME": str(home)}).journal_dir)
    data = {"from": "idle", "to": to, "event": "Stop"}
    journal.append(Event("agent.changed", data, ref, iso(time.time() - ago), "core"))


@pytest.fixture
def two(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tmux_server):
    config = tmp_path / "actl" / "config"
    config.mkdir(parents=True)
    (config / "config.toml").write_text('[[hosts]]\nname = "box2"\n')
    restore = records.use(make_context(tmp_path))
    home = tmp_path / "home2"
    (home / "actl" / "config").mkdir(parents=True)
    socket = json.dumps(str(tmux_server.socket))
    (home / "actl" / "config" / "config.toml").write_text(f"[tmux]\nsocket = {socket}\n")
    fakessh.install(tmp_path, monkeypatch, {"box2": home})
    setup.run(setup.plan("box2", work=tmp_path), yes=True)
    remote.forget()
    groupmap.forget()
    yield home / "actl", tmp_path / "actl"
    restore()
    remote.forget()
    groupmap.forget()


def test_two_machines(two, monkeypatch: pytest.MonkeyPatch) -> None:
    box2, box1 = two
    change(box1, "box1/fake-a", "working", 60)
    change(box2, "box2/fake-b", "done", 30)
    with web.InProcessServer([ApiRoutes()], Backend(None)) as server:
        http = server.session()
        whole = http.get("/api/history").json()
        assert [e["ref"] for e in whole["events"]] == ["box2/fake-b", "box1/fake-a"]
        assert whole["stale"] == []
        change(box2, "box2/fake-b", "working", 5)  # nobody over there indexes it
        newest = http.get("/api/history").json()
        assert newest["events"][0]["data"]["to"] == "working" and len(newest["events"]) == 3
        lanes = http.get("/api/history/lanes").json()
        assert {lane["ref"] for lane in lanes["lanes"]} == {"box1/fake-a", "box2/fake-b"}

        monkeypatch.setenv(fakessh.MAP_ENV, "{}")  # box2 is gone
        away = http.get("/api/history").json()
        assert away["stale"] == ["box2"]
        assert [e["id"] for e in away["events"]] == [e["id"] for e in newest["events"]]

    def actl(*argv: str) -> dict:
        command = [sys.executable, "-m", "agentctl_core", "history", *argv, "--json"]
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=30, env=os.environ, check=True
        )
        return json.loads(done.stdout)

    before = actl("--here")
    assert [e["ref"] for e in before["events"]] == ["box1/fake-a"]
    assert actl("--rebuild-index", "--here", "--since", "24h") == before
