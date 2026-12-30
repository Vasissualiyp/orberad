"""The checks `actl doctor` has for agent operations."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from agentctl_core import agents
from agentctl_core.agents import names
from agentctl_core.cli import doctor
from agentctl_core.harness.opencode import launch, store
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths


def booted(config: dict | None = None) -> Booted:
    return boot([CorePoints()], paths=Paths.from_env(), config=Config(config))


def check(fn: Any, config: dict | None = None) -> str:
    return fn(booted(config)).status


@pytest.mark.parametrize("kind", doctor.HARNESS_KINDS)
def test_harness_binaries_are_looked_up(kind: str) -> None:
    missing = {"harness": {kind: {"command": ["no-such-program-x"]}}}
    assert doctor.harness_check(booted(), kind, "h").status == "ok"  # the stubs on PATH
    assert doctor.harness_check(booted(missing), kind, "h").status == "warn"


def test_the_new_ids_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(names, "words", lambda category: ("otter", "heron"))
    ids = {c.id for c in doctor.run_checks(booted())}
    assert ids >= {"harness.claude", "harness.codex", "harness.opencode", "opencode.plugin",
                   "opencode.db", "names.words", "models.deny", "worktree.root",
                   "revive.pending", "discover.sockets", "hooks.global"}  # fmt: skip


def test_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert check(doctor.plugin_check) == "ok"
    monkeypatch.setattr(launch, "PLUGIN_DIR", tmp_path)
    assert check(doctor.plugin_check) == "fail"


def test_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "opencode.db"
    config = {"harness": {"opencode": {"db": str(path)}}}
    assert check(doctor.database_check, config) == "ok"  # none yet
    path.write_text("not a database")
    assert check(doctor.database_check, config) == "warn"
    monkeypatch.setattr(store, "connect", lambda p: type("Db", (), {"close": lambda s: None})())
    assert check(doctor.database_check, config) == "ok"


def test_words_deny_and_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        names, "words", lambda category: ("agent",) if category == "bad" else ("otter",)
    )
    assert check(doctor.words_check) == "ok"
    assert check(doctor.words_check, {"names": {"hosts": {"box1": "bad"}}}) == "warn"
    assert check(doctor.deny_check, {"models": {"deny": ["*x*"]}}) == "ok"
    assert check(doctor.deny_check, {"models": {"deny": [" "]}}) == "warn"
    for root, status in ((str(tmp_path), "ok"), ("relative", "fail"), ("/nonexistent", "fail")):
        assert check(doctor.worktree_check, {"agents": {"worktree_root": root}}) == status


def test_revive_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agents, "revive_pending", lambda: ("a", "b"))
    assert check(doctor.revive_check) == "ok"  # no state directory, so nothing is asked
    assert not Paths.from_env().state_dir.exists()
    Paths.from_env().ensure()
    found = doctor.revive_check(booted())
    assert (found.status, found.detail) == ("warn", "2 agent(s)")
    monkeypatch.setattr(agents, "revive_pending", lambda: ())
    assert check(doctor.revive_check) == "ok"


def test_extra_sockets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # a socket path must be short
    with socket.socket(socket.AF_UNIX) as server:
        server.bind("s")
        assert check(doctor.sockets_check, {"discover": {"extra_sockets": ["s"]}}) == "ok"
    (tmp_path / "file").write_text("")
    for bad in ("file", "missing"):
        assert check(doctor.sockets_check, {"discover": {"extra_sockets": [bad]}}) == "warn"


def test_global_hooks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert doctor.hooks_check(booted()).detail == "not installed"
    command = "python -m agentctl_core.hook claude Stop --global"
    data = {"hooks": {"Stop": [{"hooks": [{"command": command}]}]}}
    (tmp_path / "settings.json").write_text(json.dumps(data))
    assert doctor.hooks_check(booted()).detail.startswith("installed")
    (tmp_path / "settings.json").write_text("{")
    assert check(doctor.hooks_check) == "warn"
