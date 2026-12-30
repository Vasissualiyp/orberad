"""The index as a file: its tables, the writer's lock, and what happens when it is damaged.

The file is never replaced while in use. A damaged or foreign one is moved aside and a new one is
made.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import sqlite3
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from agentctl_core.kernel import log
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import ensure_dir

SCHEMA = "2"
POLL = 0.05
_NETWORK = (
    "nfs nfs4 cifs smb3 smbfs fuse.sshfs sshfs 9p ceph glusterfs lustre gpfs beegfs "
    "fuse.gcsfuse afs"
)
NO_WAL = frozenset(_NETWORK.split())
_TABLES = (
    "CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL)",
    "CREATE TABLE cursor(day TEXT PRIMARY KEY, off INTEGER, inode INTEGER, size INTEGER)",
    "CREATE TABLE ev(id TEXT PRIMARY KEY, t REAL NOT NULL, ts TEXT NOT NULL, kind TEXT NOT NULL,"
    " ref TEXT, host TEXT NOT NULL, ret TEXT NOT NULL, data TEXT NOT NULL, w TEXT)",
    "CREATE INDEX ev_t ON ev(t, id)",
    "CREATE INDEX ev_ref ON ev(ref, t)",
    "CREATE INDEX ev_host ON ev(host, t)",
    "CREATE INDEX ev_kind ON ev(kind, t)",
    # `w` is the state an event gives its agent's lane (lanes.word): the lanes read this alone
    "CREATE INDEX ev_lane ON ev(ref, t, w) WHERE w IS NOT NULL",
)


class _Foreign(sqlite3.DatabaseError):
    """A sound database that is not ours."""


def id_key(ident: str) -> tuple[str, int]:
    """Order of event ids: the offset at the end counts as a number, so that events of the same
    moment keep the order they were written in."""
    head, _, tail = ident.rpartition(":")
    return (f"{head}:", int(tail)) if tail.isdigit() else (ident, 0)


def _collate(a: str, b: str) -> int:
    x, y = id_key(a), id_key(b)
    return (x > y) - (x < y)


def damaged(error: sqlite3.DatabaseError) -> bool:
    name = getattr(error, "sqlite_errorname", "") or ""
    return isinstance(error, _Foreign) or name.startswith(("SQLITE_CORRUPT", "SQLITE_NOTADB"))


def wal_ok(path: Path, mounts: str = "/proc/self/mounts") -> bool:
    """Whether the file system under `path` has the shared memory that WAL needs."""
    if not sys.platform.startswith("linux"):
        return True
    try:
        lines = Path(mounts).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return True
    real = os.path.realpath(path)
    best, kind = "", ""
    for line in lines:
        fields = line.split()
        if len(fields) < 3:
            continue
        point = fields[1].encode().decode("unicode_escape")  # spaces are written as \040
        inside = real == point or real.startswith(point.rstrip("/") + "/")
        if inside and len(point) >= len(best):  # the later of two mounts on one point wins
            best, kind = point, fields[2]
    return kind not in NO_WAL


class DbFile:
    """An SQLite file with our tables: one writer under a lock, readers without one."""

    def __init__(self, path: Path, *, wal: bool | None = None) -> None:
        self.path = Path(path).absolute()
        self._wal = wal
        self.resets = 0  # damaged files moved aside; an answer made before one is incomplete

    def close(self) -> None:
        """Nothing stays open between calls."""

    # -- files and locking

    @contextlib.contextmanager
    def lock(self, wait: float) -> Iterator[bool]:
        """Holds the writer's lock if it could be had within `wait` seconds."""
        ensure_dir(self.path.parent)
        lock = self.path.with_name("index.lock")
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            deadline = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        yield False
                        return
                    time.sleep(POLL)
            yield True
        finally:
            os.close(fd)

    def _sides(self) -> list[Path]:
        return [self.path.with_name(self.path.name + s) for s in ("-wal", "-shm")]

    def move_aside(self, *, leftover: bool = False) -> None:
        """Under the lock: the file and its side files get one common new name. `leftover`:
        only side files of an index that was removed are there, which is no damage."""
        stamp = int(time.time())
        while True:
            base = self.path.with_name(f"{self.path.name}.bad-{stamp}")
            targets = [base, *(base.with_name(base.name + s) for s in ("-wal", "-shm"))]
            if not any(t.exists() for t in targets):
                break
            stamp += 1
        for old, new in zip([self.path, *self._sides()], targets, strict=True):
            with contextlib.suppress(FileNotFoundError):
                os.rename(old, new)
        if leftover:
            log.get("timeline").info("side files of a removed index were set aside as %s-*", base)
        else:
            log.get("timeline").warning("the index could not be used and was set aside as %s", base)

    def _discard(self, inode: int) -> None:
        """A reader found the file damaged."""
        with self.lock(2.0) as held:
            if not held:
                return
            with contextlib.suppress(FileNotFoundError):
                if self.path.stat().st_ino == inode:
                    self.move_aside()
        self.resets += 1

    def _open(self, host: str) -> sqlite3.Connection:
        """Under the lock: a connection to a file that has our tables."""
        if not self.path.exists():
            if any(side.exists() for side in self._sides()):
                self.move_aside(leftover=True)  # they belong to a file that is gone
            os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT, 0o600))
        db = sqlite3.connect(self.path, isolation_level=None, timeout=2.0)
        try:
            db.create_collation("evid", _collate)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables and "meta" not in tables:
                raise _Foreign("not a timeline index")
            wal = wal_ok(self.path) if self._wal is None else self._wal
            with contextlib.suppress(sqlite3.OperationalError):  # a reader is in the way
                db.execute(f"PRAGMA journal_mode={'WAL' if wal else 'DELETE'}")
            db.execute(f"PRAGMA synchronous={'NORMAL' if wal else 'FULL'}")
            if not tables or self.meta_of(db, "schema") != SCHEMA:
                db.execute("BEGIN IMMEDIATE")
                for name in tables:
                    db.execute(f'DROP TABLE "{name}"')
                for statement in _TABLES:
                    db.execute(statement)
                self.put_meta(db, "schema", SCHEMA)
                self.put_meta(db, "host", host)
                db.execute("COMMIT")
        except BaseException:
            db.close()
            raise
        return db

    def write(self, host: str, work: Callable[[sqlite3.Connection], Any]) -> Any:
        """Under the lock: run `work`, once more on a new file if the old one was damaged."""
        for attempt in (1, 2):
            try:
                with contextlib.closing(self._open(host)) as db:
                    return work(db)  # closing rolls back what was not committed
            except sqlite3.DatabaseError as error:
                if attempt == 2 or not damaged(error):
                    raise
                self.move_aside()
                self.resets += 1
        raise AssertionError("unreachable")

    def read(self, work: Callable[[sqlite3.Connection], Any], empty: Any) -> Any:
        try:
            inode = self.path.stat().st_ino
        except FileNotFoundError:
            return empty
        try:
            uri = f"{self.path.as_uri()}?mode=ro"
            with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=2.0)) as db:
                db.create_collation("evid", _collate)
                return work(db)
        except sqlite3.DatabaseError as error:
            if damaged(error):
                self._discard(inode)
            elif "no such" not in str(error):  # a file still being set up has no tables
                if "locked" not in str(error) and "busy" not in str(error):
                    raise
                raise Refused("busy", "the index is being written; try again") from error
            return empty

    @staticmethod
    def meta_of(db: sqlite3.Connection, key: str) -> str | None:
        row = db.execute("SELECT v FROM meta WHERE k = ?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def put_meta(db: sqlite3.Connection, key: str, value: str) -> None:
        db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    def meta(self, key: str) -> str | None:
        return self.read(lambda db: self.meta_of(db, key), None)

    def set_meta(self, key: str, value: str) -> None:
        self._maintain(lambda db: self.put_meta(db, key, value))

    def _maintain(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        """Change an existing index under the lock; nothing happens while there is none."""
        host = self.meta("host")
        if host is None:
            return 0
        with self.lock(10.0) as held:
            if not held:
                raise Refused("busy", "the index is being written; try again")
            return self.write(host, work)
