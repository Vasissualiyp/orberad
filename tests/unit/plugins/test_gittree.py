"""Writing the tree of a commit."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentctl_core.plugins import gitsafe, gittree, lock
from agentctl_core.testing.plugins import git_repo, make_tree


@pytest.fixture
def origin(tmp_path: Path) -> tuple[Path, Path, str]:
    tree = make_tree(tmp_path / "tree", "demo")
    bare = tmp_path / "origin.git"
    return tree, bare, git_repo(tree, bare)


def source(bare: Path) -> gitsafe.Source:
    return gitsafe.parse_source(str(bare), allow_local=True)


def test_export(tmp_path: Path, origin) -> None:
    tree, bare, _ = origin
    (tree / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (tree / "run.sh").chmod(0o755)
    commit = git_repo(tree, bare)
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, source(bare))
    dest = tmp_path / "demo" / commit[:12]
    digest = gittree.export(repo, commit, dest)

    assert digest == lock.tree_digest(dest)
    assert (dest / lock.MARKER).read_text() == f"{digest}\n"
    assert (dest / "plugin.toml").read_bytes() == (tree / "plugin.toml").read_bytes()
    assert list((dest / "src" / "actl_demo" / "__pycache__").glob("plugin.*.pyc"))
    for path in dest.rglob("*"):
        if path.is_file():
            assert not path.stat().st_mode & 0o222, path
    assert (dest / "run.sh").stat().st_mode & 0o111
    assert not (dest / "plugin.toml").stat().st_mode & 0o111
    assert [p.name for p in dest.parent.iterdir()] == [dest.name]


def test_export_keeps_the_same_tree_and_refuses_another(tmp_path: Path, origin) -> None:
    _, bare, first = origin
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, source(bare))
    dest = tmp_path / "demo" / first[:12]
    digest = gittree.export(repo, first, dest)
    before = (dest / "plugin.toml").stat().st_ino
    assert gittree.export(repo, first, dest) == digest
    assert (dest / "plugin.toml").stat().st_ino == before

    (dest / "plugin.toml").chmod(0o644)
    (dest / "plugin.toml").write_text("edited", encoding="utf-8")
    with pytest.raises(gitsafe.GitError, match="something else"):
        gittree.export(repo, first, dest)
    assert [p.name for p in dest.parent.iterdir()] == [dest.name]


def test_export_of_a_tree_that_does_not_compile(tmp_path: Path, origin) -> None:
    tree, bare, _ = origin
    (tree / "src" / "actl_demo" / "bad.py").write_text("def (:\n", encoding="utf-8")
    commit = git_repo(tree, bare)
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, source(bare))
    gittree.export(repo, commit, tmp_path / "out")
    assert (tmp_path / "out" / "src" / "actl_demo" / "bad.py").is_file()
