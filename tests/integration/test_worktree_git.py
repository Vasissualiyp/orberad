"""Starting in a git worktree, with real git in a temporary directory."""

import os
import subprocess
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context


def git(cwd, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "alice")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "alice@example.com")
    ctx = make_context(tmp_path, tmux=FakeTmux())
    harness = InMemoryHarness()
    restore_ctx, restore_harness = records.use(ctx), install_harness(harness)
    repo = tmp_path / "demo-project"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a").write_text("1")
    git(repo, "add", "a")
    git(repo, "commit", "-qm", "one")

    def start(worktree, cwd=repo):
        spec = StartSpec("memory", str(cwd), Actor("cli", human=True), worktree=worktree)
        return agents.start(spec)

    yield start, repo, harness
    restore_harness()
    restore_ctx()


def test_the_automatic_branch_and_a_dirty_checkout(env) -> None:
    start, repo, _ = env
    (repo / "a").write_text("changed")
    rec = start("")
    slug = rec.name or rec.key[-8:]
    path = Path(f"{repo.resolve()}-wt-{slug}")
    assert rec.cwd == str(path) and rec.branch == rec.refs["worktree"] == f"agent/{slug}"
    assert rec.project == "demo-project"
    assert rec.extra["git_common"] == str(repo.resolve() / ".git")
    assert (path / "a").read_text() == "1" and (repo / "a").read_text() == "changed"
    assert git(repo, "status", "--porcelain") == "M a"


def test_given_and_existing_branches(env) -> None:
    start, repo, _ = env
    assert start("side line").cwd.endswith("-wt-side-line")
    git(repo, "branch", "agent/old")
    rec = start("old")
    assert git(rec.cwd, "rev-parse", "--abbrev-ref", "HEAD") == "agent/old"
    for name in ("old", "a..b"):
        with pytest.raises(Refused):
            start(name)


def test_not_a_repository(env, tmp_path: Path) -> None:
    start, _, _ = env
    (tmp_path / "plain").mkdir()
    with pytest.raises(Refused, match="not a git repository"):
        start("", cwd=tmp_path / "plain")


def test_a_failed_start_leaves_no_worktree(env) -> None:
    start, repo, harness = env
    harness.files = {"../escape": "x"}
    with pytest.raises(HarnessError):
        start("doomed")
    assert "doomed" not in git(repo, "worktree", "list")


def test_a_failed_start_keeps_a_worktree_that_holds_changes(env, monkeypatch) -> None:
    start, repo, harness = env

    def launch(spec):
        (Path(spec.cwd) / "work.txt").write_text("something an agent made")
        raise HarnessError("it broke after writing")

    monkeypatch.setattr(harness, "launch", launch)
    with pytest.raises(HarnessError):
        start("busy")
    path = Path(f"{repo.resolve()}-wt-busy")
    assert (path / "work.txt").exists() and str(path) in git(repo, "worktree", "list")


def test_git_says_why_a_worktree_cannot_be_made(env, tmp_path: Path) -> None:
    start, _, _ = env
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q", "-b", "main")
    with pytest.raises(Refused) as caught:
        start("first", cwd=empty)
    assert str(caught.value) != "git worktree add failed" and "HEAD" in str(caught.value)
