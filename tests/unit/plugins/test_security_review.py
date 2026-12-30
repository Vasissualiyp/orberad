"""Findings of the independent security review of installing and updating plugins.

Each test fails without the fix it is named after; the repositories are built by the tests.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.plugins.test_install import Env
from tests.unit.plugins.test_security_git import person_config

from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import gitsafe, install, lock, ops, safe
from agentctl_core.plugins import trial as trials


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_a_damaged_lock_does_not_make_prune_delete_the_installed_trees(env: Env) -> None:
    """A lock that cannot be read is set aside and read as empty: the next install's prune
    took every tree of every other plugin with it."""
    first = env.add("demo")
    (env.paths.plugins_dir / "lock.json").write_text("{not json")
    env.add("other")
    assert (env.tree(first) / lock.MARKER).is_file()
    assert (env.paths.plugins_dir / "demo" / "repo.git").is_dir()


def test_a_removed_plugins_tree_that_a_server_ran_is_still_pruned_later(env: Env) -> None:
    """What the fix above keeps is only what a lost lock would lose: a removed plugin's
    leftover tree, without its clone, still goes."""
    first = env.add("demo")
    leftover = env.tree(first)
    (env.paths.plugins_dir / "demo" / "repo.git").rename(env.root / "moved.git")
    lock.drop(env.paths, "demo")
    install.prune(env.paths)
    assert not leftover.exists()


def test_no_trial_starts_once_the_server_stops(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """stop_all() ends the trials that run; a job's thread that starts one right after would
    leave a plugin's code running with nobody to stop it."""
    marker = tmp_path / "started"
    code = f"open({str(marker)!r}, 'w').close()"
    monkeypatch.setattr(trials, "child_argv", lambda *args: [sys.executable, "-c", code])
    monkeypatch.setattr(trials, "_stopping", threading.Event())
    trials.stop_all()
    result = trials.run(Paths.from_env(), timeout=10)
    assert not result["ok"] and "stops" in result["reason"]
    assert not marker.exists()


def test_a_person_who_allows_ftp_is_not_redirected_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A named protocol rule of the person's configuration beats our general one, and git lets
    an https server redirect to any protocol that is allowed."""
    person_config(tmp_path, monkeypatch, '[protocol "ftp"]\n\tallow = always\n')
    with pytest.raises(gitsafe.GitError, match="not allowed"):
        gitsafe.git(["ls-remote", "ftp://127.0.0.1:9/x.git"], timeout=20)


def test_a_strangers_ssh_server_gets_no_agent_and_no_forwarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An index may name an ssh URL. With `ForwardAgent yes` for every host in the person's
    ssh configuration, the fetch, before anything was agreed, would lend that server the
    person's ssh agent: their keys, for as long as the fetch lasts."""
    seen = tmp_path / "seen"
    stubs = tmp_path / "bin"
    stubs.mkdir()
    (stubs / "ssh").write_text(f'#!/bin/sh\necho "$*" >>"{seen}"\nexit 1\n')
    (stubs / "ssh").chmod(0o755)
    for name in ("GIT_SSH_COMMAND", "GIT_SSH"):
        monkeypatch.delenv(name, raising=False)
    person_config(tmp_path, monkeypatch, "")
    monkeypatch.setenv("PATH", f"{stubs}:{os.environ['PATH']}")
    wanted = gitsafe.parse_source("ssh://example.com/x.git", allow_local=False)
    with pytest.raises(gitsafe.GitError):
        gitsafe.fetch(tmp_path / "repo.git", wanted)
    said = seen.read_text()
    for option in ("BatchMode=yes", "ForwardAgent=no", "ClearAllForwardings=yes"):
        assert f"-o {option}" in said


@pytest.fixture
def server() -> Iterator[subprocess.Popen]:
    """A process that stands for a server still loading its plugins."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield proc
    proc.kill()
    proc.wait()


def loading_marker(env: Env, pid: int, ticks: str, plugins: dict) -> None:
    store = JsonStore(env.paths.state_dir / "web-start.json")
    store.write({"pid": pid, "ticks": ticks, "phase": "loading", "safe": False, "plugins": plugins})


def test_a_server_that_is_still_loading_keeps_its_trees(env: Env, server) -> None:
    """web.json names what a server loaded only once it serves: until then a remove deleted the
    tree it was importing from."""
    commit = env.add("demo")
    loading_marker(env, server.pid, safe._ticks(server.pid), {"demo": commit})
    done = ops.remove(env.paths, env.config(), "demo")
    assert done["kept"] == [commit[:12]] and (env.tree(commit) / lock.MARKER).is_file()


def test_a_pid_used_again_is_not_a_loading_server(env: Env, server) -> None:
    commit = env.add("demo")
    loading_marker(env, server.pid, "1", {"demo": commit})  # another start time
    assert lock.in_use(env.paths) == {}
    assert ops.remove(env.paths, env.config(), "demo")["kept"] == []


def test_the_start_marker_names_what_the_server_will_load(env: Env) -> None:
    commit = env.add("demo")
    env.config()
    safe.begin(env.paths)
    marker = JsonStore(env.paths.state_dir / "web-start.json").read()
    assert marker["plugins"] == {"demo": commit} and marker["phase"] == "loading"
    assert marker["ticks"] == safe._ticks(os.getpid()) != ""
    assert lock.in_use(env.paths) == {"demo": {commit}}
    assert safe.decide(env.paths, {}, "web") == (False, "")
