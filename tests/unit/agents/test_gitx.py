import importlib
import os
import subprocess
from pathlib import Path

from agentctl_core.agents import gitx

start = importlib.import_module("agentctl_core.agents.start")


def git(cwd, *args) -> None:
    who = ["-c", "user.name=alice", "-c", "user.email=alice@example.com"]
    subprocess.run(["git", "-C", str(cwd), *who, *args], check=True, timeout=10)


def test_outside_a_repository(tmp_path) -> None:
    assert gitx.top(tmp_path) is None
    assert gitx.state(tmp_path) == {}
    assert gitx.exclude(tmp_path) is False
    code, said = gitx.run(tmp_path / "none", "status")
    assert code != 0 and "none" in said  # git's own words on failure


def test_in_a_repository(tmp_path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "sub").mkdir()
    assert gitx.state(tmp_path) == {"repo": True, "branch": "main", "dirty": 0, "head": ""}
    assert gitx.top(tmp_path / "sub") == tmp_path.resolve()
    assert gitx.exclude(tmp_path / "sub") and not gitx.exclude(tmp_path)
    assert (tmp_path / ".git" / "info" / "exclude").read_text().count("/.actl/") == 1
    (tmp_path / "f").write_text("x")
    git(tmp_path, "add", "f")
    git(tmp_path, "commit", "-q", "-m", "one")
    (tmp_path / "f").write_text("y")
    state = gitx.state(tmp_path)
    assert (state["branch"], state["dirty"], len(state["head"]) >= 7) == ("main", 1, True)


def test_a_repository_cannot_make_git_run_its_commands(tmp_path: Path) -> None:
    """An agent can write the configuration of the repository it works in."""
    ran = tmp_path / "ran"
    ran.mkdir()

    def note(name: str) -> str:
        script = tmp_path / f"{name}.sh"
        script.write_text(f'#!/bin/sh\necho x >>"{ran}/{name}"\ncat\n')
        script.chmod(0o755)
        return str(script)

    top = tmp_path / "repo"
    inner = top / "inner"
    inner.mkdir(parents=True)
    ident = ["-c", "user.name=alice", "-c", "user.email=alice@example.com"]

    def git(where: Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(where), *ident, *args], check=True, capture_output=True)

    for where in (inner, top):
        git(where, "init", "-q")
        (where / "a.txt").write_text("one\n")
        if where == top:
            (top / ".gitattributes").write_text("*.txt filter=evil\n")
        git(where, "add", ".")
        git(where, "commit", "-qm", "one")
    git(inner, "config", "core.fsmonitor", note("inner-fsmonitor"))
    git(top, "config", "core.fsmonitor", note("fsmonitor"))
    for kind in ("clean", "smudge", "process"):
        git(top, "config", f"filter.evil.{kind}", note(kind))
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "post-checkout").symlink_to(note("hook"))
    git(top, "config", "core.hooksPath", str(hooks))
    for name in list(ran.iterdir()):
        name.unlink()  # what the preparation itself set off
    os.utime(top / "a.txt", (1, 1))  # git has to look at the content again
    (top / "a.txt").write_text("two\n")

    assert gitx.state(top)["dirty"] == 1
    assert gitx.top(top) == top
    assert gitx.run(top, "worktree", "add", str(tmp_path / "wt"), "-b", "agent/x", "HEAD")[0] == 0
    assert (tmp_path / "wt" / "a.txt").read_text() == "one\n"
    assert start._git_info(str(top))[0] == "repo"
    assert sorted(p.name for p in ran.iterdir()) == []
