"""lock.json: entries, their earlier versions, enable switches and tree digests."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

import pytest

from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import lock


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


def item(commit: str | None, version: str = "0.1.0", **more: object) -> dict:
    return {
        "source": {"kind": "git", "url": "https://example.com/actl-sample.git", "ref": ""},
        "commit": commit,
        "tree": f"sha256:{commit}",
        "version": version,
        "enabled": True,
        "installed": "2030-01-01T12:00:00+00:00",
        **more,
    }


def commits(paths: Paths) -> list[str]:
    return [p["commit"] for p in lock.entry(paths, "sample")["previous"]]


def test_default(paths: Paths) -> None:
    data = lock.read(paths)
    assert (data["plugins"], data["overrides"], data["python"]) == ({}, {}, {})
    assert lock.entry(paths, "sample") is None
    assert lock.store(paths).path == paths.plugins_dir / "lock.json"
    assert not lock.store(paths).path.exists()


def test_put_moves_the_current_into_previous(paths: Paths) -> None:
    lock.put(paths, "sample", item("aaa", "0.0.1", trial=None))
    assert lock.entry(paths, "sample")["previous"] == []
    lock.put(paths, "sample", item("bbb", "0.0.2"))
    past = lock.entry(paths, "sample")["previous"]
    assert past == [
        {
            "commit": "aaa",
            "tree": "sha256:aaa",
            "version": "0.0.1",
            "installed": "2030-01-01T12:00:00+00:00",
        }
    ]
    lock.put(paths, "sample", item("ccc"))
    lock.put(paths, "sample", item("ddd"))
    assert commits(paths) == ["ccc", "bbb"]
    lock.put(paths, "sample", item("ddd", enabled=False))
    assert commits(paths) == ["ccc", "bbb"]
    lock.put(paths, "sample", item("bbb"))  # a rollback
    assert commits(paths) == ["ddd", "ccc"]
    assert stat.S_IMODE(lock.store(paths).path.stat().st_mode) == 0o600


def test_put_keeps_unknown_keys(paths: Paths) -> None:
    lock.put(paths, "sample", item("aaa", note="kept", trial={"ok": True}))
    lock.put(paths, "sample", item("bbb"))
    entry = lock.entry(paths, "sample")
    assert entry["note"] == "kept"
    assert "trial" not in entry


def test_a_linked_entry_leaves_no_previous(paths: Paths) -> None:
    lock.put(paths, "sample", item(None))
    lock.put(paths, "sample", item("aaa"))
    assert commits(paths) == []


def test_set_enabled_in_one_write(paths: Paths) -> None:
    lock.put(paths, "sample", item("aaa"))
    before = lock.read(paths)["rev"]
    data = lock.set_enabled(paths, iter(["sample", "nixed"]), False)
    assert data["rev"] == before + 1
    assert data["plugins"]["sample"]["enabled"] is False
    assert data["overrides"] == {"nixed": {"enabled": False}}
    data = lock.set_enabled(paths, ["nixed"], True)
    assert data["overrides"] == {"nixed": {"enabled": True}}
    assert data["plugins"]["sample"]["enabled"] is False


def test_drop(paths: Paths) -> None:
    lock.put(paths, "sample", item("aaa"))
    rev = lock.drop(paths, "other")["rev"]
    assert lock.read(paths)["rev"] == rev
    assert lock.drop(paths, "sample")["plugins"] == {}
    assert lock.entry(paths, "sample") is None


def test_tree_dir(paths: Paths) -> None:
    found = lock.tree_dir(paths, "sample", "0123456789abcdef" * 2)
    assert found == paths.plugins_dir / "sample" / "0123456789ab"


def test_tree_digest_format(tmp_path: Path) -> None:
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "run").write_bytes(b"2")
    (tmp_path / "b" / "run").chmod(0o555)
    (tmp_path / "a").write_bytes(b"1")
    lines = (
        f"644 {hashlib.sha256(b'1').hexdigest()} a\n755 {hashlib.sha256(b'2').hexdigest()} b/run\n"
    )
    expected = "sha256:" + hashlib.sha256(lines.encode()).hexdigest()
    assert lock.tree_digest(tmp_path) == expected


def test_tree_digest_is_stable_and_ignores_what_is_added_later(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    file = tmp_path / "src" / "a.py"
    file.write_text("x = 1\n")
    first = lock.tree_digest(tmp_path)
    (tmp_path / ".actl-tree").write_text(first + "\n")
    (tmp_path / "src" / "__pycache__").mkdir()
    (tmp_path / "src" / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"code")
    file.chmod(0o444)
    os.symlink("a.py", tmp_path / "src" / "link")
    assert lock.tree_digest(tmp_path) == first


def test_tree_digest_skips_byte_code_at_any_depth(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("")
    first = lock.tree_digest(tmp_path)
    deep = tmp_path / "src" / "pkg" / "__pycache__" / "inner"
    deep.mkdir(parents=True)
    (deep / "data.txt").write_text("x")
    (deep.parent / "other.py").write_text("x")
    (tmp_path / "src" / "pkg" / "loose.pyc").write_bytes(b"x")
    (tmp_path / "top.pyc").write_bytes(b"x")
    assert lock.tree_digest(tmp_path) == first
    (tmp_path / "src" / "pkg" / "real.py").write_text("")
    assert lock.tree_digest(tmp_path) != first


def test_tree_digest_of_a_missing_tree_fails(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        lock.tree_digest(tmp_path / "gone")


def test_in_use_reads_web_json(paths: Paths) -> None:
    assert lock.in_use(paths) == {}
    web = JsonStore(paths.state_dir / "web.json")
    loaded = {"sample": {"commit": "aaa"}, "mine": {"commit": None}}
    web.write({"pid": os.getpid(), "plugins": loaded})
    assert lock.in_use(paths) == {"sample": {"aaa"}}
    web.write({"pid": 2**22 + 1, "plugins": loaded})  # above the largest pid of Linux
    assert lock.in_use(paths) == {}
