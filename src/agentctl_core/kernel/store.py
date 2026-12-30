"""Versioned JSON files with atomic writes and a lock per file."""

from __future__ import annotations

import contextlib
import copy
import errno
import fcntl
import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from agentctl_core.kernel import log
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import Conflict, StoreError, StoreVersionError

# Called as fn(path, moved_to, error) when a corrupt file has been moved aside.
on_corrupt: list[Callable[[Path, Path, str], None]] = []


def _log() -> logging.Logger:
    return log.get("store")  # not at import: the level comes from the environment


class _Thread(threading.local):
    def __init__(self) -> None:
        self.held: dict[tuple[int, str], int] = {}  # (pid, lock file) -> depth
        self.reports: list[tuple[Path, Path, str]] = []  # waiting for the locks to be released


_thread = _Thread()


class _Corrupt(Exception):
    pass


def ensure_dir(path: Path) -> None:
    """Create a directory and its missing parents, all of them 0700."""
    missing = []
    while not path.is_dir() and path != path.parent:
        missing.append(path)
        path = path.parent
    for directory in reversed(missing):
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            if not directory.is_dir():
                raise


def _flush_reports() -> None:
    reports, _thread.reports = _thread.reports, []
    for path, moved_to, error in reports:
        _log().error("corrupt file %s moved to %s: %s", path, moved_to.name, error)
        for callback in list(on_corrupt):
            try:
                callback(path, moved_to, error)
            except Exception:
                _log().exception("corrupt-file callback failed")


class JsonStore:
    """One JSON object with `v` (schema version) and `rev` (write counter)."""

    def __init__(
        self,
        path: Path,
        *,
        v: int = 1,
        default: Callable[[], dict] | None = None,
        migrate: Callable[[dict, int], dict] | None = None,
        clock: Clock | None = None,
        check: Callable[[dict], None] | None = None,
    ) -> None:
        """`check` looks at a decoded object and raises ValueError, TypeError, KeyError or
        AttributeError when it is not of this store's shape; it then counts as corrupt."""
        self.path = Path(path)
        self._v = v
        self._default = default
        self._migrate = migrate
        self._check = check
        self._clock = clock or SystemClock()
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")

    def read(self) -> dict:
        """A private copy of the stored object; the default when there is no file."""
        try:
            data = self._load()
        except _Corrupt:
            data = self._set_aside()
        if data is None:
            fresh = copy.deepcopy(self._default()) if self._default else {}
            return {**fresh, "v": self._v, "rev": 0}
        if data["v"] < self._v and self._migrate:
            rev = data["rev"]
            data = {**self._migrate(data, data["v"]), "v": self._v, "rev": rev}
        return data

    def update(self, fn: Callable[[dict], dict | None], *, expect_rev: int | None = None) -> dict:
        """Read, change and write under the lock; fn returning None writes nothing."""
        with self.lock():
            current = self.read()
            if expect_rev is not None and expect_rev != current["rev"]:
                raise Conflict(current["rev"])
            new = fn(copy.deepcopy(current))
            if new is None:
                return current
            if not isinstance(new, dict):
                raise StoreError(f"{self.path.name}: the new value is not an object")
            return self._save({**new, "v": self._v, "rev": current["rev"] + 1})

    def write(self, data: dict, *, expect_rev: int | None = None) -> dict:
        return self.update(lambda _current: data, expect_rev=expect_rev)

    def remove(self) -> None:
        if not self.path.parent.is_dir():
            return
        with self.lock():
            self.path.unlink(missing_ok=True)
            self._lock_path.unlink(missing_ok=True)

    @contextmanager
    def lock(self) -> Iterator[None]:
        """Exclusive across threads and processes; re-entrant within a thread."""
        key = (os.getpid(), os.path.abspath(self._lock_path))
        held = _thread.held
        if key in held:
            held[key] += 1
            try:
                yield
            finally:
                held[key] -= 1
            return
        fd = self._acquire()
        held[key] = 1
        try:
            yield
        finally:
            del held[key]
            os.close(fd)  # releases the flock
            if not held:
                _flush_reports()

    def _acquire(self) -> int:
        while True:
            ensure_dir(self.path.parent)
            fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                # remove() may have deleted the file while we waited for it.
                if os.fstat(fd).st_ino == os.stat(self._lock_path).st_ino:
                    return fd
            except FileNotFoundError:
                pass
            except OSError as error:
                os.close(fd)
                if error.errno == errno.ENOLCK:
                    message = f"file locking is not supported on {self.path.parent}"
                    raise StoreError(message) from error
                raise
            except BaseException:
                os.close(fd)
                raise
            os.close(fd)

    def _load(self) -> dict | None:
        """The object on disk with `v` and `rev` filled in, or None when there is no file."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise StoreError(f"cannot read {self.path}: {error.strerror}") from error
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise _Corrupt(str(error)) from error
        if not isinstance(data, dict):
            raise _Corrupt("not a JSON object")
        data.setdefault("v", self._v)
        data.setdefault("rev", 0)
        if type(data["v"]) is not int or type(data["rev"]) is not int:
            raise _Corrupt("v and rev must be integers")
        if data["v"] > self._v:
            raise StoreVersionError(
                f"{self.path} has version {data['v']}, this program knows {self._v}"
            )
        if self._check:
            try:
                self._check(data)
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                raise _Corrupt(str(error) or type(error).__name__) from error
        return data

    def _set_aside(self) -> dict | None:
        """Move a corrupt file out of the way, unless a writer has replaced it meanwhile."""
        with self.lock():
            try:
                return self._load()
            except _Corrupt as error:
                stamp = self._clock.now()
                moved = self._free_name(stamp)
                os.replace(self.path, moved)
                _thread.reports.append((self.path, moved, str(error)))
                return None

    def _free_name(self, now: float) -> Path:
        stamp = datetime.fromtimestamp(now, UTC).strftime("%Y%m%dT%H%M%SZ")
        base = f"{self.path.name}.corrupt-{stamp}"
        moved, number = self.path.with_name(base), 1
        while moved.exists():
            number += 1
            moved = self.path.with_name(f"{base}.{number}")
        return moved

    def _save(self, data: dict) -> dict:
        ensure_dir(self.path.parent)
        fd, tmp = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent
        )
        try:
            # A lone surrogate (an undecodable file name) is written as its JSON \u escape.
            with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace") as handle:
                json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            stored = json.loads(Path(tmp).read_bytes())
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        _sync_dir(self.path.parent)
        return stored


def _sync_dir(directory: Path) -> None:
    with contextlib.suppress(OSError):  # some file systems refuse to sync a directory
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
