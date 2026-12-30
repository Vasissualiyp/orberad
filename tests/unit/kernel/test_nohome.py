"""Without HOME nothing asks the password database for one (contract 3.1)."""

import subprocess
import sys
from pathlib import Path

import pytest

from agentctl_core.kernel.errors import NoHome
from agentctl_core.kernel.paths import Paths, expand_user
from agentctl_core.testing.homeguard import without_home

# a question of the program's for the account's home ends the child; the standard library asks
# for itself (sysconfig, on import) and reads nothing there
NO_ACCOUNT = """
import pwd, sys
real = pwd.getpwuid
def asked(uid):
    frame = sys._getframe(1)
    while "posixpath" in frame.f_code.co_filename or "pathlib" in frame.f_code.co_filename:
        frame = frame.f_back
    if "agentctl_core" in frame.f_code.co_filename:
        print("asked the password database:", frame.f_code.co_filename, file=sys.stderr)
        raise SystemExit(70)
    return real(uid)
pwd.getpwuid = asked
"""
READERS = """
import importlib
sessions = importlib.import_module("agentctl_core.agents.sessions")  # not the function
from agentctl_core.cli import hookinstall
from agentctl_core.harness.claude import subagents
from agentctl_core.harness.codex import transcript
from agentctl_core.harness.opencode import store
from agentctl_core.kernel.errors import HarnessError, NoHome
from agentctl_core.model.types import Agent

rec = Agent(key="claude-a", host="box1", kind="claude", session_id="abc")
assert sessions.files("claude") == [] == sessions.files("codex")
assert subagents.source(rec) is None and transcript.source(rec) is None
for call, error in ((lambda: store.db_path({}), HarnessError), (hookinstall.settings_file, NoHome)):
    try:
        call()
    except error as refused:
        assert "HOME is not set" in str(refused)
    else:
        raise SystemExit("not refused")
assert store.db_path({"db": "/srv/x.db"}).name == "x.db"
"""


def child(env: dict[str, str], *args: str, **kwargs) -> subprocess.CompletedProcess:
    with without_home():
        return subprocess.run(
            [sys.executable, "-I", *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            **kwargs,
        )


def run_actl(env: dict[str, str], argv: list[str], **kwargs) -> subprocess.CompletedProcess:
    code = f"{NO_ACCOUNT}\nfrom agentctl_core.entry import main\nraise SystemExit(main({argv!r}))"
    return child(env, "-c", code, **kwargs)


def test_paths_need_home_or_actl_home_or_all_four_xdg_roots(tmp_path: Path) -> None:
    roots = {f"XDG_{n}_HOME": str(tmp_path / n) for n in ("CONFIG", "DATA", "STATE", "CACHE")}
    assert Paths.from_env(roots).state_dir == tmp_path / "STATE" / "agentctl-core"
    for env in ({}, {"HOME": ""}, dict(list(roots.items())[:3])):
        with pytest.raises(NoHome):
            Paths.from_env(env)
    with pytest.raises(NoHome):
        expand_user("~/x", {})
    assert expand_user("~/x", {"HOME": "/home/alice"}) == "/home/alice/x"
    assert expand_user("/a/~", {}) == "/a/~"


@pytest.mark.parametrize("argv", [["ls"], ["hook", "status"], ["web", "status"]])
def test_a_command_refuses_in_one_sentence(argv) -> None:
    done = run_actl({}, argv)
    assert done.returncode == 1, done
    assert done.stderr.startswith("actl: HOME is not set") and done.stderr.count("\n") == 1, done


def test_with_actl_home_the_program_runs_and_readers_find_nothing(tmp_path: Path) -> None:
    env = {"ACTL_HOME": str(tmp_path / "actl")}
    done = run_actl(env, ["ls"])
    assert done.returncode == 0, done.stderr
    done = run_actl(env, ["doctor"])  # one check cannot say, the others still do
    assert "hooks.global" in done.stdout and "HOME is not set" in done.stdout, done
    done = child(env, "-c", NO_ACCOUNT + READERS)
    assert done.returncode == 0, done.stderr


def test_the_hook_says_it_and_ends_well() -> None:
    env = {"ACTL_AGENT": "claude-0a1b2c3d4e5f"}
    done = run_actl(env, ["hook", "claude", "Stop"], input="{}")
    assert (done.returncode, done.stdout) == (0, ""), done
    assert done.stderr.startswith("actl hook: HOME is not set") and done.stderr.count("\n") == 1
