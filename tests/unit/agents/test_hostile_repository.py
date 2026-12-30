"""What a repository's own configuration, or the environment of the caller, could make git start.
Every way leaves a mark in the same file; no mark may appear."""

from __future__ import annotations

import importlib
import os
import subprocess
import time
from pathlib import Path

import pytest

from agentctl_core.agents import gitx, records, worktree
from agentctl_core.testing.agents import make_context

start = importlib.import_module("agentctl_core.agents.start")


def git(cwd, *args: str) -> str:
    who = ["-c", "user.name=alice", "-c", "user.email=alice@example.com"]
    argv = ["git", "-C", str(cwd), *who, *args]
    return subprocess.run(argv, check=True, capture_output=True, text=True, timeout=10).stdout


@pytest.fixture(autouse=True)
def context(tmp_path):
    restore = records.use(make_context(tmp_path / "ctx"))
    yield
    restore()


@pytest.fixture
def trap(tmp_path):
    """(a program that leaves a mark and passes its input on, the mark)."""
    marker, program = tmp_path / "ran", tmp_path / "trap.sh"
    program.write_text(f"#!/bin/sh\necho x >>{marker}\nexec cat\n")
    program.chmod(0o755)
    return str(program), marker


@pytest.fixture
def repo(tmp_path) -> Path:
    path = tmp_path / "r"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("one\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "one")
    return path


def commit_filtered(path: Path, name: str) -> None:
    (path / ".gitattributes").write_text(f"*.txt filter={name}\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "filtered")


def look(path: Path) -> dict:
    """All that the agent operations ask git about a directory, and a worktree for an agent."""
    state = gitx.state(path)
    gitx.exclude(path)
    start._git_info(str(path))
    made = worktree.create(str(path), "agent/x")
    worktree.remove(str(path), made)
    return state


def changed(path: Path) -> None:
    (path / "a.txt").write_text("two\n")  # as long as before: git has to read it
    os.utime(path / "a.txt", (1, 1))


@pytest.mark.parametrize("name", ["plain", "with.dot", "with=sign", "With Space"])
@pytest.mark.parametrize("kind", ["clean", "smudge", "process"])
def test_a_filter_of_the_repository_is_not_started(repo, trap, name, kind) -> None:
    commit_filtered(repo, name)
    git(repo, "config", f"filter.{name}.{kind}", trap[0])
    git(repo, "config", f"filter.{name}.required", "true")
    changed(repo)
    assert look(repo)["dirty"] == 1
    assert not trap[1].exists()


def test_a_filter_of_one_worktree_or_an_included_file(repo, trap, tmp_path) -> None:
    (repo / ".gitattributes").write_text("*.txt filter=one\n*.md filter=two\n")
    (repo / "b.md").write_text("one\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "more")
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--worktree", "filter.one.clean", trap[0])
    (tmp_path / "more.conf").write_text(f'[filter "two"]\n\tclean = {trap[0]}\n')
    git(repo, "config", "include.path", str(tmp_path / "more.conf"))
    changed(repo)
    assert look(repo)["dirty"] == 1
    assert not trap[1].exists()


@pytest.mark.parametrize("condition", ["onbranch:agent/**", "gitdir:**/worktrees/**"])
def test_a_filter_that_holds_in_the_new_worktree_only(repo, trap, tmp_path, condition) -> None:
    commit_filtered(repo, "late")
    (tmp_path / "late.conf").write_text(f'[filter "late"]\n\tsmudge = {trap[0]}\n')
    git(repo, "config", f"includeIf.{condition}.path", str(tmp_path / "late.conf"))
    look(repo)
    assert not trap[1].exists()


def test_the_new_worktree_holds_the_files(repo) -> None:
    made = Path(worktree.create(str(repo), "agent/x"))
    assert (made / "a.txt").read_text() == "one\n" and gitx.state(made)["dirty"] == 0


def test_a_filter_of_the_person_still_counts(repo) -> None:
    """One of the account's own config is the person's choice (large files, for example)."""
    git(repo, "config", "--global", "filter.mine.clean", "tr b a")
    git(repo, "config", "--global", "filter.mine.smudge", "tr a c")
    (repo / "a.txt").write_text("aaa\n")
    commit_filtered(repo, "mine")
    (repo / "a.txt").write_text("bab\n")
    os.utime(repo / "a.txt", (1, 1))
    assert gitx.state(repo)["dirty"] == 0
    assert (Path(worktree.create(str(repo), "agent/x")) / "a.txt").read_text() == "ccc\n"


def test_hooks_and_the_monitor_are_not_started(repo, trap) -> None:
    events = ("post-index-change", "query-watchman", "post-checkout", "reference-transaction")
    for event in events:
        (repo / ".git" / "hooks" / event).symlink_to(trap[0])
        git(repo, "config", f"hook.own-{event}.command", trap[0])  # git 2.54: a hook by name
        git(repo, "config", f"hook.own-{event}.event", event)
    git(repo, "config", "core.fsmonitor", trap[0])
    trap[1].unlink(missing_ok=True)  # the preparation itself set them off
    changed(repo)
    look(repo)
    assert not trap[1].exists()


def test_a_partial_clone_does_not_ask_its_remote(repo, trap, tmp_path) -> None:
    for name, value in (
        ("core.repositoryFormatVersion", "1"),
        ("extensions.partialClone", "far"),
        ("remote.far.promisor", "true"),
        ("remote.far.url", f"ext::{trap[0]}"),
        ("protocol.ext.allow", "always"),
    ):
        git(repo, "config", name, value)
    for name in git(repo, "rev-parse", "HEAD^{tree}", "HEAD:a.txt").split():
        (repo / ".git" / "objects" / name[:2] / name[2:]).rename(tmp_path / name)
    changed(repo)
    gitx.state(repo)
    start._git_info(str(repo))
    gitx.run(repo, "worktree", "add", str(tmp_path / "w"), "HEAD")
    assert not trap[1].exists()


def test_the_callers_git_variables_do_not_count(repo, trap, tmp_path, monkeypatch) -> None:
    trace, conf = tmp_path / "trace", tmp_path / "caller.conf"
    conf.write_text(f"[core]\n\tfsmonitor = {trap[0]}\n")
    commit_filtered(repo, "caller")
    changed(repo)
    for name, value in {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "filter.caller.clean",
        "GIT_CONFIG_VALUE_0": trap[0],
        "GIT_CONFIG_PARAMETERS": f"'filter.caller.clean'='{trap[0]}'",
        "GIT_CONFIG_GLOBAL": str(conf),
        "GIT_TRACE2_EVENT": str(trace),
        "GIT_TRACE": str(trace),
        "GIT_OBJECT_DIRECTORY": str(tmp_path),
        "GIT_COMMON_DIR": str(tmp_path),
        "GIT_NAMESPACE": "x",
    }.items():
        monkeypatch.setenv(name, value)
    assert look(repo)["dirty"] == 1
    assert not trap[1].exists() and not trace.exists()


def test_reading_takes_no_index_lock(repo) -> None:
    before = (repo / ".git" / "index").stat().st_mtime_ns
    os.utime(repo / "a.txt", (1, 1))  # a status would refresh the index
    gitx.state(repo)
    assert (repo / ".git" / "index").stat().st_mtime_ns == before


@pytest.mark.parametrize("what", ["link", "pipe"])
def test_exclude_writes_to_a_plain_file_only(repo, tmp_path, what) -> None:
    exclude, other = repo / ".git" / "info" / "exclude", tmp_path / "other"
    exclude.unlink(missing_ok=True)
    if what == "link":
        other.write_text("keep\n")
        exclude.symlink_to(other)
    else:
        os.mkfifo(exclude)
    assert gitx.exclude(repo) is False
    assert what == "pipe" or other.read_text() == "keep\n"


def fake_git(tmp_path: Path, monkeypatch, body: str) -> None:
    program = tmp_path / "bin" / "git"
    program.parent.mkdir()
    program.write_text(f"#!/bin/sh\n{body}\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.parametrize("body", ["sleep 20 &\nsleep 20", "sleep 20 &"])
def test_the_time_limit_holds_while_a_grandchild_has_the_pipe(tmp_path, monkeypatch, body) -> None:
    fake_git(tmp_path, monkeypatch, body)
    began = time.monotonic()
    assert gitx.run(tmp_path, "rev-parse", timeout=0.5) == (-1, "")
    assert time.monotonic() - began < 10


def test_too_much_output_is_no_answer(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(gitx, "OUTPUT_MAX", 1000)
    fake_git(tmp_path, monkeypatch, "while :; do echo 0123456789; done")
    assert gitx.run(tmp_path, "rev-parse") == (-1, "")
