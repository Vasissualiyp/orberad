"""Sources, fetching and reading."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentctl_core.kernel.errors import Refused
from agentctl_core.plugins import gitsafe
from agentctl_core.testing.homeguard import without_home
from agentctl_core.testing.plugins import git_repo, make_tree

ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENV |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def run_git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", f"--git-dir={repo}", *args],
        env={**os.environ, **ENV},
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def origin(tmp_path: Path) -> tuple[Path, Path, str]:
    tree = make_tree(tmp_path / "tree", "demo")
    bare = tmp_path / "origin.git"
    return tree, bare, git_repo(tree, bare)


def source(bare: Path, ref: str = "") -> gitsafe.Source:
    return gitsafe.parse_source(str(bare), ref=ref, allow_local=True)


@pytest.mark.parametrize(
    ("text", "url", "ref"),
    [
        ("https://example.com/a.git", "https://example.com/a.git", ""),
        ("https://example.com:8443/x/a@v1.2", "https://example.com:8443/x/a", "v1.2"),
        ("ssh://git@example.com/x.git", "ssh://git@example.com/x.git", ""),
        ("ssh://git@example.com:22/x.git@v1", "ssh://git@example.com:22/x.git", "v1"),
        ("git@example.com:x/y.git", "git@example.com:x/y.git", ""),
        ("git@example.com:x/y.git@v1", "git@example.com:x/y.git", "v1"),
        ("example.com:y.git", "example.com:y.git", ""),
        ("https://example.com/a@feature/x", "https://example.com/a@feature/x", ""),
        ("https://example.com/a@" + "0" * 40, "https://example.com/a", "0" * 40),
    ],
)
def test_remote_sources(text: str, url: str, ref: str) -> None:
    assert gitsafe.parse_source(text, allow_local=False) == gitsafe.Source(url, ref, False)


def test_local_sources_are_made_absolute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    home = os.environ["HOME"]
    for text, url in [
        ("/srv/a", "/srv/a"),
        ("./a", f"{tmp_path}/a"),
        ("../a", f"{tmp_path.parent}/a"),
        ("~/a", f"{home}/a"),
        ("file:///srv/a", "file:///srv/a"),
    ]:
        assert gitsafe.parse_source(text, allow_local=True) == gitsafe.Source(url, "", True), text
    assert gitsafe.parse_source("./a@v1", allow_local=True).ref == "v1"


def test_ref_given_apart_or_twice() -> None:
    found = gitsafe.parse_source("https://example.com/a", ref="feature/x", allow_local=False)
    assert found.ref == "feature/x"
    with pytest.raises(Refused) as caught:
        gitsafe.parse_source("https://example.com/a@v1", ref="v2", allow_local=False)
    assert caught.value.code == "bad_request"


def test_redact_url() -> None:
    assert gitsafe.redact_url("https://u:pw@example.com/a") == "https://example.com/a"
    assert gitsafe.redact_url("ssh://git:pw@example.com/a") == "ssh://git@example.com/a"
    assert gitsafe.redact_url("ssh://git@example.com/a") == "ssh://git@example.com/a"


@pytest.mark.parametrize("ref", ["", "main", "v1"])
def test_fetch_by_name(tmp_path: Path, origin, ref: str) -> None:
    _, bare, first = origin
    if ref == "v1":
        run_git(bare, "tag", "-a", "-m", "one", "v1", first)
    assert gitsafe.fetch(tmp_path / "r.git", source(bare, ref)) == first


def test_fetch_by_commit_and_again(tmp_path: Path, origin) -> None:
    tree, bare, first = origin
    repo = tmp_path / "r.git"
    assert gitsafe.fetch(repo, source(bare)) == first
    second = git_repo(tree, bare)
    assert gitsafe.fetch(repo, source(bare)) == second
    assert gitsafe.fetch(repo, source(bare, first)) == first


def test_fetch_of_a_missing_ref(tmp_path: Path, origin) -> None:
    with pytest.raises(gitsafe.GitError) as raised:
        gitsafe.fetch(tmp_path / "r.git", source(origin[1], "nothing"))
    assert str(raised.value) == (
        f"could not fetch {origin[1]}: it has no branch, tag or commit nothing"
    )


@pytest.mark.parametrize(
    ("err", "said"),
    [
        (
            "ssh: connect to host box1 port 22: Connection refused\r\n"
            "fatal: Could not read from remote repository.\n\nPlease make sure ...\n",
            "ssh: connect to host box1 port 22: Connection refused",
        ),
        (
            "remote: Repository not found.\nfatal: repository 'https://example.com/x/' not found\n",
            "there is no git repository there",
        ),
        ("hint: try this\nerror: something else\n", "something else"),
        ("", "git ended with exit 128"),
    ],
)
def test_one_plain_line_of_what_git_said(err: str, said: str) -> None:
    assert gitsafe._why(err, 128) == said


def test_commit_info(tmp_path: Path, origin) -> None:
    _, bare, first = origin
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, source(bare))
    info = gitsafe.commit_info(repo, first)
    assert info["commit"] == first
    assert info["subject"] == "A version of the plugin"
    assert info["date"].endswith("+00:00")


def test_subjects_and_rewritten(tmp_path: Path, origin) -> None:
    tree, bare, first = origin
    repo = tmp_path / "r.git"
    second = git_repo(tree, bare)
    gitsafe.fetch(repo, source(bare))
    assert gitsafe.subjects(repo, first, second) == (["A version of the plugin"], False)

    run_git(bare, "update-ref", "refs/heads/main", first)
    (tree / "new.txt").write_text("x", encoding="utf-8")
    third = git_repo(tree, bare)
    gitsafe.fetch(repo, source(bare))
    assert gitsafe.subjects(repo, second, third) == (["A version of the plugin"], True)
    # An old commit the clone never had still counts as a rewrite.
    lines, rewritten = gitsafe.subjects(repo, "1" * 40, third, limit=1)
    assert (len(lines), rewritten) == (1, True)


def test_changed_files(tmp_path: Path, origin) -> None:
    tree, bare, first = origin
    (tree / "LICENSE").unlink()
    (tree / "new.txt").write_text("x", encoding="utf-8")
    (tree / "plugin.toml").write_text("changed", encoding="utf-8")
    second = git_repo(tree, bare)
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, source(bare))
    found = gitsafe.changed_files(repo, first, second)
    assert (found["added"], found["changed"], found["removed"]) == (1, 1, 1)
    assert found["list"] == [
        {"path": "LICENSE", "change": "D"},
        {"path": "new.txt", "change": "A"},
        {"path": "plugin.toml", "change": "M"},
    ]
    short = gitsafe.changed_files(repo, first, second, limit=1)
    assert (len(short["list"]), short["removed"]) == (1, 1)


def test_read_blob(tmp_path: Path, origin) -> None:
    tree, bare, first = origin
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, source(bare))
    assert gitsafe.read_blob(repo, first, "plugin.toml") == (tree / "plugin.toml").read_bytes()
    with pytest.raises(gitsafe.GitError, match="larger"):
        gitsafe.read_blob(repo, first, "plugin.toml", limit=10)
    with pytest.raises(gitsafe.GitError):
        gitsafe.read_blob(repo, first, "missing")


@pytest.mark.parametrize("chosen", [False, True])
def test_ssh_asks_nothing_unless_the_person_chose_theirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chosen: bool
) -> None:
    seen = tmp_path / "seen"
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, word in (("ssh", "default"), ("my-ssh", "theirs")):
        script = stubs / name
        script.write_text(f'#!/bin/sh\necho "{word} $*" >>"{seen}"\nexit 1\n')
        script.chmod(0o755)
    settings = tmp_path / "gitconfig"
    settings.write_text(f"[core]\n\tsshCommand = {stubs / 'my-ssh'}\n" if chosen else "")
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("PATH", f"{stubs}{os.pathsep}{os.environ['PATH']}")
    wanted = gitsafe.parse_source("ssh://example.com/x.git", allow_local=False)
    with pytest.raises(gitsafe.GitError):
        gitsafe.fetch(tmp_path / "repo.git", wanted)
    said = seen.read_text().splitlines()
    if chosen:
        assert said and all(line.startswith("theirs ") for line in said)
    else:
        assert any("BatchMode=yes" in line for line in said)


def test_a_failed_fetch_leaves_nothing_unfinished(tmp_path: Path, origin) -> None:
    _, bare, commit = origin
    fresh = tmp_path / "fresh.git"
    with pytest.raises(gitsafe.GitError):
        gitsafe.fetch(fresh, source(bare, "no-such-branch"))
    assert not fresh.exists()  # a clone made by the failed call goes whole

    kept = tmp_path / "kept.git"
    gitsafe.fetch(kept, source(bare))
    left = kept / "objects" / "pack" / "tmp_pack_abc"  # what a killed git leaves
    left.write_bytes(b"x" * 1000)
    half = kept / "objects" / "tmp_objdir-incoming-abc"
    half.mkdir()
    with pytest.raises(gitsafe.GitError):
        gitsafe.fetch(kept, source(bare, "no-such-branch"))
    assert not left.exists() and not half.exists()
    assert gitsafe.commit_info(kept, commit)["commit"] == commit  # history stays


@pytest.mark.skipif(not hasattr(os, "waitid"), reason="no waitid here")
def test_the_group_is_killed_before_its_leader_is_reaped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Once reaped, the number of the leader may be another group's, which the kill would meet."""
    told = []

    def watch() -> None:
        told.append(1)
        if len(told) == 1:  # the child ends before it is looked at again
            time.sleep(0.5)
            return
        raise gitsafe.GitError("stopped by the watch")

    unreaped = []
    kill = os.killpg

    def killpg(pid: int, sig: int) -> None:
        try:
            found = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            found = None
        unreaped.append(found is not None)
        kill(pid, sig)

    monkeypatch.setattr(gitsafe.os, "killpg", killpg)
    argv = [sys.executable, "-c", "print('x')"]
    with without_home(), pytest.raises(gitsafe.GitError, match="stopped by the watch"):
        gitsafe.run_bounded(argv, env={}, timeout=10, max_out=1000, watch=watch)
    assert unreaped == [True]
