from pathlib import Path

import pytest

from agentctl_core.agents import gitx, worktree
from agentctl_core.kernel.errors import Refused

CHECKOUT = ("reset", "--hard", "--quiet", "--no-recurse-submodules")


class Git:
    """gitx as the worktree code sees it: answers by the git subcommand."""

    def __init__(self, top: Path | None, branches=(), checked_out=(), fail: str = "") -> None:
        self.found, self.branches, self.fail = top, set(branches), fail
        self.checked_out = checked_out
        self.calls: list[tuple[str, ...]] = []

    def run(self, cwd, *args, timeout=5):
        self.calls.append(args)
        if args[0] == "check-ref-format":
            return (1 if " " in args[-1] else 0), ""
        if args[0] == "rev-parse":
            return (0 if args[-1].removeprefix("refs/heads/") in self.branches else 1), ""
        if args[0] == "reset":
            return 0, ""
        if args[1] == "list":
            return 0, "".join(f"branch refs/heads/{b}\n" for b in self.checked_out)
        return (128, "Preparing\nfatal: no\n") if self.fail else (0, "")


@pytest.fixture
def git(env, monkeypatch):
    def install(**kwargs):
        fake = Git(kwargs.pop("top", env.project), **kwargs)
        monkeypatch.setattr(gitx, "run", fake.run)
        monkeypatch.setattr(gitx, "top", lambda cwd: fake.found)
        return fake

    return install


def test_a_new_branch_starts_from_head(env, git) -> None:
    fake = git()
    path = worktree.create(str(env.project), "agent/otter")
    assert path == f"{env.project.resolve()}-wt-otter"
    # made without files, then checked out from inside (gitx: includes of the new worktree)
    add = ("worktree", "add", "--no-checkout", "-b", "agent/otter", path, "HEAD")
    assert fake.calls[-2:] == [add, CHECKOUT]


def test_a_name_becomes_a_branch() -> None:
    assert worktree.branch_for("side line") == "agent/side-line"
    with pytest.raises(Refused, match="not a worktree name"):
        worktree.branch_for(" ..")


def test_an_existing_branch_is_checked_out(env, git) -> None:
    fake = git(branches=["b"])
    path = worktree.create(str(env.project), "b")
    assert fake.calls[-2:] == [("worktree", "add", "--no-checkout", path, "b"), CHECKOUT]


@pytest.mark.parametrize(
    ("kwargs", "branch", "text"),
    [
        ({"top": None}, "b", "not a git repository"),
        ({}, "a b", "not a branch name"),
        ({"branches": ["b"], "checked_out": ["b"]}, "b", "checked out"),
        ({"fail": "yes"}, "b", "fatal: no"),
    ],
)
def test_refusals(env, git, kwargs, branch, text) -> None:
    git(**kwargs)
    with pytest.raises(Refused, match=text):
        worktree.create(str(env.project), branch)


def test_a_configured_root_and_an_existing_path(env, git, tmp_path) -> None:
    git()
    env.ctx.paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    env.ctx.paths.config_file.write_text(f'[agents]\nworktree_root = "{tmp_path}/trees"\n')
    from agentctl_core.kernel import config

    env.ctx.config = config.load(env.ctx.paths)
    assert worktree.create(str(env.project), "b").endswith("/trees/demo-project/b")
    (tmp_path / "trees" / "demo-project" / "c").mkdir(parents=True)
    with pytest.raises(Refused, match="worktree exists"):
        worktree.create(str(env.project), "c")
