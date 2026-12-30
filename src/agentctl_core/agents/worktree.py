"""A git worktree for a new agent."""

from __future__ import annotations

import os
import re
from pathlib import Path

from agentctl_core.agents import gitx, records
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import expand_user

ADD_TIMEOUT_S = 60.0  # a checkout of a large repository takes a while


def branch_for(name: str) -> str:
    """The branch of the worktree a person or the program names `name` (contract 9.1)."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")[:40]
    if not slug:
        raise Refused("bad_request", f"not a worktree name: {name!r}")
    return f"agent/{slug}"


def create(cwd: str, branch: str) -> str:
    """A new worktree beside the repository of `cwd` on `branch`, which is created from HEAD
    when there is none; returns its directory."""
    top = gitx.top(cwd)
    if top is None:
        raise Refused("bad_request", "not a git repository")
    if gitx.run(cwd, "check-ref-format", "--branch", branch)[0] != 0 or branch.startswith("@"):
        raise Refused("bad_request", f"not a branch name: {branch!r}")
    path = _path(top, branch.removeprefix("agent/").replace("/", "-"))
    if os.path.lexists(path):
        raise Refused("bad_request", f"worktree exists: {path}")
    add = ["worktree", "add", "--no-checkout"]
    args = [*add, "-b", branch, str(path), "HEAD"]
    if gitx.run(cwd, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")[0] == 0:
        listed = gitx.run(cwd, "worktree", "list", "--porcelain")[1].splitlines()
        if f"branch refs/heads/{branch}" in listed:
            raise Refused("bad_request", f"branch {branch} is checked out in another worktree")
        args = [*add, str(path), branch]
    code, out = gitx.run(cwd, *args, timeout=ADD_TIMEOUT_S)
    if code != 0:
        raise _failed(out)
    # checked out from inside: an include can hold for the new worktree alone ("onbranch:",
    # "gitdir:"), and its filters are seen from there only
    checkout = ["reset", "--hard", "--quiet", "--no-recurse-submodules"]
    code, out = gitx.run(path, *checkout, timeout=ADD_TIMEOUT_S)
    if code != 0:
        gitx.run(cwd, "worktree", "remove", "--force", str(path))
        raise _failed(out)
    return os.path.realpath(path)


def _failed(out: str) -> Refused:
    last = out.strip().splitlines()[-1:] or ["git worktree add failed"]
    return Refused("bad_request", last[0])


def remove(cwd: str, path: str) -> None:
    """Take back the worktree a failed start made; git keeps one that holds any change."""
    gitx.run(path, "worktree", "remove", path)  # from inside, as for the checkout


def _path(top: Path, slug: str) -> Path:
    configured = records.context().config.get("agents.worktree_root", "")
    if not configured:
        return top.parent / f"{top.name}-wt-{slug}"
    root = Path(expand_user(configured))
    if not root.is_absolute():
        raise Refused("bad_request", "[agents] worktree_root must be an absolute path")
    return root / top.name / slug
