from __future__ import annotations

import logging
import os
import sqlite3
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.types import Event
from agentctl_core.timeline.derive import DeriveCtx
from agentctl_core.timeline.index import Index, wal_ok

CTX = DeriveCtx("box1", {})
ALL = {"start": 0.0, "end": 2e9, "limit": 100_000}
HOLD = """
import fcntl, sys
handle = open(sys.argv[1], "a")
fcntl.flock(handle, fcntl.LOCK_EX)
print("held", flush=True)
sys.stdin.read()
"""


@contextmanager
def held(lock: Path) -> Iterator[None]:
    """Another process holds the writer's lock."""
    process = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(lock)], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    try:
        assert process.stdout.readline() == b"held\n"
        yield
    finally:
        process.communicate(timeout=10)


def put(journal: Path, n: int, *, day: int = 2, ref: str = "box1/fake-a1") -> None:
    ts = f"2026-01-{day:02}T10:00:{n % 60:02}+00:00"
    Journal(journal).append(Event("agent.renamed", {"name": f"n{n}"}, scope=ref, ts=ts))


def names(index: Index, **kwargs) -> list[str]:
    return [e.data["name"] for e in index.events(**{**ALL, **kwargs})]


@pytest.fixture
def journal(tmp_path: Path) -> Path:
    return tmp_path / "journal"


@pytest.fixture
def index(tmp_path: Path) -> Index:
    return Index(tmp_path / "index.db", wal=True)


def test_incremental_equals_rebuild(journal: Path, index: Index, tmp_path: Path) -> None:
    for burst, day in enumerate((2, 2, 3)):
        for n in range(burst * 10, burst * 10 + 10):
            put(journal, n, day=day)
        assert index.catch_up(journal, CTX) == 10
    other = Index(tmp_path / "second" / "index.db", wal=True)
    assert other.rebuild(journal, CTX) == 30
    assert other.events(**ALL) == index.events(**ALL) and len(names(index)) == 30
    assert stat.S_IMODE(index.path.stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "index.lock").stat().st_mode) == 0o600


def test_equal_moments_read_back_in_write_order(journal: Path, index: Index) -> None:
    for n in range(40):  # the offsets pass from three to four digits
        put(journal, n * 60)
    index.catch_up(journal, CTX)
    newest_first = names(index)
    assert newest_first == [f"n{n * 60}" for n in range(39, -1, -1)]
    first = index.events(**{**ALL, "limit": 7})[-1]
    before = (1767348000.0, first.id)  # all are of one moment
    assert names(index, before=before) == newest_first[7:]


def test_a_held_lock_means_no_pass(journal: Path, index: Index, tmp_path: Path) -> None:
    put(journal, 1)
    with held(tmp_path / "index.lock"):
        assert index.catch_up(journal, CTX) == 0
        assert index.behind(journal)
        assert not index.catch_up_to_end(journal, CTX, budget_s=0.2)
        with pytest.raises(Refused) as error:
            index.rebuild(journal, CTX, wait=0.1)
        assert error.value.code == "busy"
    assert index.catch_up(journal, CTX) == 1
    assert not index.behind(journal)


def test_rebuild_is_in_place_and_a_reader_keeps_its_snapshot(journal: Path, index: Index) -> None:
    put(journal, 1)
    index.catch_up(journal, CTX)
    inode = index.path.stat().st_ino
    reader = sqlite3.connect(index.path, isolation_level=None)
    reader.execute("BEGIN")
    count = lambda: reader.execute("SELECT count(*) FROM ev").fetchone()[0]  # noqa: E731
    assert count() == 1
    put(journal, 2)
    assert index.rebuild(journal, CTX) == 2
    assert count() == 1
    reader.execute("COMMIT")
    assert count() == 2 and index.path.stat().st_ino == inode
    reader.close()


def _leftovers(index: Index) -> tuple[sqlite3.Connection, list[Path]]:
    """An index whose -wal stays because a connection is open."""
    keeper = sqlite3.connect(index.path)
    keeper.execute("SELECT count(*) FROM ev").fetchone()
    return keeper, [index.path.with_name(index.path.name + s) for s in ("-wal", "-shm")]


def test_a_leftover_wal_is_moved_aside(
    journal: Path, index: Index, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    put(journal, 1)
    index.catch_up(journal, CTX)
    keeper, sides = _leftovers(index)
    put(journal, 2)
    index.catch_up(journal, CTX)
    assert all(side.exists() for side in sides)
    index.path.rename(tmp_path / "taken")
    with caplog.at_level(logging.INFO, logger="actl"):
        index.catch_up(journal, CTX)
    assert names(index) == ["n2", "n1"]
    assert len(list(tmp_path.glob("index.db.bad-*-wal"))) == 1
    # Removing the index by hand is no damage: nothing alarming is said.
    assert caplog.records and all(r.levelno < logging.WARNING for r in caplog.records)
    keeper.close()


def test_a_corrupt_file_is_moved_aside_and_rebuilt(
    journal: Path, index: Index, tmp_path: Path
) -> None:
    put(journal, 1)
    index.catch_up(journal, CTX)
    index.path.write_bytes(b"this is no database " * 500)
    for side in ("-wal", "-shm"):
        index.path.with_name(f"index.db{side}").write_bytes(b"junk")
    assert index.catch_up_to_end(journal, CTX, budget_s=5)
    assert names(index) == ["n1"] and index.resets >= 1
    bad = sorted(p.name.partition(".bad-")[2].partition("-")[2] for p in tmp_path.glob("*.bad-*"))
    assert bad == ["", "shm", "wal"]


def test_a_reader_that_finds_damage_says_so(journal: Path, index: Index, tmp_path: Path) -> None:
    put(journal, 1)
    index.path.write_bytes(b"junk" * 1000)
    assert index.events(**ALL) == [] and index.resets == 1 and not index.path.exists()


def test_a_foreign_database_is_moved_aside(journal: Path, index: Index, tmp_path: Path) -> None:
    put(journal, 1)
    other = sqlite3.connect(index.path)
    other.execute("CREATE TABLE ev(x)")
    other.commit()
    other.close()
    assert index.events(**ALL) == []
    assert index.catch_up(journal, CTX) == 1 and names(index) == ["n1"]
    assert list(tmp_path.glob("index.db.bad-*"))


def test_another_schema_or_host_is_read_again(journal: Path, index: Index) -> None:
    put(journal, 1)
    index.catch_up(journal, CTX)
    db = sqlite3.connect(index.path)
    db.execute("UPDATE meta SET v = '0' WHERE k = 'schema'")
    db.commit()
    db.close()
    assert index.behind(journal) and index.catch_up(journal, CTX) == 1
    assert index.catch_up(journal, DeriveCtx("box9", {})) == 1
    assert [e.id.partition(":")[0] for e in index.events(**ALL)] == ["box9"]


def test_a_shrunk_day_loses_its_rows_and_a_gone_day_keeps_them(journal: Path, index: Index) -> None:
    put(journal, 1, day=2)
    put(journal, 2, day=3)
    put(journal, 3, day=3)
    index.catch_up(journal, CTX)
    third = journal / "2026-01-03.jsonl"
    os.truncate(third, len(third.read_bytes().splitlines(keepends=True)[0]))
    index.catch_up(journal, CTX)
    assert names(index) == ["n2", "n1"]
    (journal / "2026-01-02.jsonl").rename(journal / "kept")
    index.catch_up(journal, CTX)
    assert names(index) == ["n2", "n1"] and not index.behind(journal)
    db = sqlite3.connect(index.path)
    assert db.execute("SELECT day FROM cursor").fetchall() == [("2026-01-03",)]
    db.close()


def test_a_missing_file_answers_empty(journal: Path, index: Index) -> None:
    assert index.events(**ALL) == [] and index.meta("retention_at") is None
    assert index.states(start=0, end=1) == ([], {}) and index.marks(start=0, end=1) == []
    assert not index.behind(journal) and index.prune({"long": 1.0}) == 0
    assert not index.path.exists()


def test_filters_and_no_group_column(journal: Path, index: Index) -> None:
    put(journal, 1, ref="box1/fake-a")
    put(journal, 2, ref="box1/fake-b")
    put(journal, 3, ref="box2/fake-c")
    index.catch_up(journal, CTX)
    assert names(index, ref="box1/fake-a") == ["n1"]
    assert names(index, refs=["box1/fake-b", "box2/fake-c"]) == ["n3", "n2"]
    assert names(index, refs=[]) == []
    assert names(index, host="box2") == ["n3"]
    assert names(index, kinds=["agent.state"]) == []
    assert [m[1] for m in index.marks(start=0, end=2e9, host="box1")] == [
        "box1/fake-a",
        "box1/fake-b",
    ]
    db = sqlite3.connect(index.path)
    assert "grp" not in str(db.execute("SELECT sql FROM sqlite_master").fetchall())
    assert "group" not in [row[1] for row in db.execute("PRAGMA table_info(ev)")]
    db.close()


def test_states_and_the_state_before(journal: Path, index: Index) -> None:
    writer = Journal(journal)
    for second, old, new in ((1, "idle", "working"), (2, "working", "done"), (9, "done", "idle")):
        data = {"from": old, "to": new}
        ts = f"2026-01-02T10:00:0{second}+00:00"
        writer.append(Event("agent.changed", data, scope="box1/fake-a1", ts=ts))
    index.catch_up(journal, CTX)
    at = 1767348000.0
    rows, before = index.states(start=at + 5, end=at + 60)
    [(t, ref, _seq, word)] = rows
    assert (t, ref, word) == (at + 9, "box1/fake-a1", "idle") and before == {"box1/fake-a1": "done"}


def test_states_of_one_moment_keep_their_order(journal: Path, index: Index) -> None:
    writer = Journal(journal)
    ts = "2026-01-02T10:00:03+00:00"
    for ref, old, new in (("box1/fake-b", "idle", "working"), ("box1/fake-a", "idle", "done")):
        writer.append(Event("agent.changed", {"from": old, "to": new}, scope=ref, ts=ts))
    for old, new in (
        ("done", "working"),
        ("working", "needs_permission"),
        ("needs_permission", "idle"),
    ):
        writer.append(Event("agent.changed", {"from": old, "to": new}, scope="box1/fake-a", ts=ts))
    index.catch_up(journal, CTX)
    rows, _ = index.states(start=0, end=2e9)
    mine = sorted((seq, word) for _t, ref, seq, word in rows if ref == "box1/fake-a")
    assert [word for _seq, word in mine] == ["done", "working", "needs_permission", "idle"]


def test_wal_off_uses_a_rollback_journal(journal: Path, tmp_path: Path) -> None:
    put(journal, 1)
    for wal, mode in ((False, "delete"), (True, "wal")):
        index = Index(tmp_path / mode / "index.db", wal=wal)
        index.catch_up(journal, CTX)
        db = sqlite3.connect(index.path)
        assert db.execute("PRAGMA journal_mode").fetchone() == (mode,)
        db.close()
        assert names(index) == ["n1"]


def test_wal_by_file_system(tmp_path: Path) -> None:
    mounts = tmp_path / "mounts"
    mounts.write_text(
        "root / ext4 rw 0 0\n"
        "host:/x /net nfs4 rw 0 0\n"
        "tmpfs /net/fast tmpfs rw 0 0\n"
        "user@box1: /mnt/with\\040space fuse.sshfs rw 0 0\n"
    )
    for path, ok in (
        ("/var/lib/x", True),
        ("/net/a", False),
        ("/netx", True),
        ("/net/fast/a", True),
        ("/mnt/with space/i", False),
    ):
        assert wal_ok(Path(path), str(mounts)) is ok, path
    assert wal_ok(tmp_path, str(tmp_path / "absent")) is True
