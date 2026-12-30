"""Workspaces kept on box1, used from box2: two homes and the fake ssh between them."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import fakessh, web
from agentctl_core.workspaces.store import WorkspaceStore

HUB_CONFIG = '[fleet]\nhub = "box1"\n'
NODE = '["python3", "-P", "-m", "agentctl_core"]'
ROOT = {"type": "panel", "id": "p-panel001", "panel": "chat", "state": {"ref": None}}


def wait_until(ready: Callable[[], bool], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < deadline, "did not happen in time"
        time.sleep(0.05)


@pytest.fixture
def machines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """box2 is this process's ACTL_HOME, box1 (the hub) is reached through the fake ssh."""
    hub_home = tmp_path / "hub"
    (hub_home / "actl" / "config").mkdir(parents=True)
    (hub_home / "actl" / "config" / "config.toml").write_text(HUB_CONFIG)
    config = Paths.from_env().config_file
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'{HUB_CONFIG}[[hosts]]\nname = "box1"\nnode = {NODE}\n')
    monkeypatch.setenv("ACTL_HOST_NAME", "box2")
    fakessh.install(tmp_path, monkeypatch, {"box1": hub_home})
    return Paths.from_env({"ACTL_HOME": str(hub_home / "actl")})


def test_save_on_one_machine_watch_and_outage(machines: Paths, tmp_path: Path) -> None:
    hub_paths = machines
    with web.ServerProcess() as server:
        http = web.pair(server.url, server.pair_link)
        body = {"name": "Desk", "root": ROOT}
        saved = http.post("/api/workspaces/w", body)
        assert saved.status == 200, (saved.body, server.logs)
        stored = json.loads((hub_paths.state_dir / "workspaces.json").read_text())
        assert stored["items"]["w"]["name"] == "Desk"
        assert not (Paths.from_env().state_dir / "workspaces.json").exists()
        journal = "".join(p.read_text() for p in hub_paths.journal_dir.glob("*.jsonl"))
        assert '"workspace.changed"' in journal
        clash = http.post("/api/workspaces/w", {**body, "expect_rev": 9})
        assert clash.status == 409 and clash.json()["current"]["rev"] == 1, clash.body

        # a change made on box1 reaches an open stream of box2's server
        stream = http.stream("/api/events", timeout=15)
        try:
            WorkspaceStore(hub_paths).save("w", "Renamed", ROOT, 1)
            started, seen = time.monotonic(), b""
            while b'"id":"w","rev":2' not in seen:
                seen += stream.readline()
                assert time.monotonic() - started < 8, seen
        finally:
            stream.connection.close()

        # box1 goes down: what is cached is served as stale, a write is refused
        (tmp_path / "ssh").write_text("#!/bin/sh\necho 'ssh: connection refused' >&2\nexit 255\n")
        cache = Paths.from_env().cache_dir / "workspaces-cache.json"
        data = json.loads(cache.read_text())
        cache.write_text(json.dumps({**data, "fetched_at": 0}))
        found = http.get("/api/workspaces").json()
        assert found["stale"] is True and [w["name"] for w in found["workspaces"]] == ["Renamed"]
        refused = http.post("/api/workspaces/x", {"name": "X", "root": {}})
        assert refused.status == 502 and refused.json()["code"] == "host_down", refused.body
        assert "(box1) does not answer; " in refused.json()["error"]
