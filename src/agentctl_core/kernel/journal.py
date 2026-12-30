"""The event journal: one JSON line per event in a file per UTC day, and a tailer for it."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO, Literal

from agentctl_core.kernel import log, redact
from agentctl_core.kernel.clock import Clock, SystemClock, iso, parse
from agentctl_core.kernel.errors import StoreError
from agentctl_core.kernel.store import ensure_dir
from agentctl_core.kernel.types import Event

STRING_CAP = 500
CUT_CAP = 100

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


def _log() -> logging.Logger:
    return log.get("journal")  # not at import: the level comes from the environment


def _capped(value: Any, cap: int) -> Any:
    """Every string redacted, then cut to `cap` characters."""
    if isinstance(value, str):
        return redact.text(value)[:cap]
    if isinstance(value, dict):
        return {key: _capped(item, cap) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_capped(item, cap) for item in value]
    return value


def _encode(line: dict[str, Any]) -> bytes:
    text = json.dumps(line, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return text.encode("utf-8", "backslashreplace") + b"\n"


def _day_of(ts: str) -> str:
    stamp = parse(ts)
    if not stamp:
        raise ValueError(f"not an ISO-8601 time: {ts!r}")
    return datetime.fromtimestamp(stamp, UTC).date().isoformat()


class Journal:
    def __init__(
        self, directory: Path, *, clock: Clock | None = None, max_line: int = 3800
    ) -> None:
        self.directory = Path(directory)
        self._clock = clock or SystemClock()
        self._max_line = max_line

    def append(self, event: Event) -> None:
        """Write one event as one line with one write call, so that writers never interleave."""
        ts = event.ts or iso(clock=self._clock)
        line = {
            "v": 1,
            "ts": ts,
            "name": event.name,
            "scope": event.scope,
            "origin": event.origin,
            "pid": os.getpid(),
            "data": _capped(event.data, STRING_CAP),
        }
        encoded = _encode(line)
        if len(encoded) > self._max_line:
            line["data"] = _capped(line["data"], CUT_CAP)
            line["cut"] = True
            encoded = _encode(line)
            if len(encoded) > self._max_line:
                raise ValueError(f"event {event.name} is too long for the journal")
        ensure_dir(self.directory)
        path = self.directory / f"{_day_of(ts)}.jsonl"
        # Read access only to see how the file ends.
        fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            # Held so that another writer's line is never seen half written below.
            fcntl.flock(fd, fcntl.LOCK_EX)
            if _torn(fd):  # an earlier line was cut short: do not join it
                encoded = b"\n" + encoded
            if os.write(fd, encoded) != len(encoded):
                raise StoreError(f"short write to {path}")
        finally:
            os.close(fd)

    def days(self) -> list[str]:
        return _days(self.directory)

    def read(self, day: str, offset: int = 0) -> Iterator[tuple[int, Event]]:
        """(offset after the line, event) for every complete, valid line from `offset`."""
        if not _DAY.match(day):
            raise ValueError(f"not a day: {day!r}")
        try:
            handle = open(self.directory / f"{day}.jsonl", "rb")  # noqa: SIM115
        except FileNotFoundError:
            return
        with handle:
            yield from _lines(handle, day, offset)


def _torn(fd: int) -> bool:
    """Whether the file ends in the middle of a line."""
    size = os.fstat(fd).st_size
    return size > 0 and os.pread(fd, 1, size - 1) != b"\n"


def _days(directory: Path) -> list[str]:
    return sorted(p.stem for p in directory.glob("*.jsonl") if _DAY.match(p.stem))


def _lines(handle: BinaryIO, day: str, offset: int) -> Iterator[tuple[int, Event]]:
    handle.seek(offset)
    for raw in handle:
        if not raw.endswith(b"\n"):
            return  # still being written
        offset += len(raw)
        event = _event(raw, f"{day}:{offset}")
        if event is not None:
            yield offset, event


def _event(raw: bytes, ident: str) -> Event | None:
    try:
        line = json.loads(raw)
        name, data = line["name"], line.get("data") or {}
        texts = [line.get(key) or "" for key in ("ts", "origin")]
        scope = line.get("scope")
        if not isinstance(name, str) or not isinstance(data, dict):
            raise TypeError("wrong types")
        if not all(isinstance(t, str) for t in texts) or not isinstance(scope, str | None):
            raise TypeError("wrong types")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        _log().debug("skipped journal line %s: %s", ident, error)
        return None
    return Event(name=name, data=data, scope=scope, ts=texts[0], origin=texts[1], id=ident)


def _complete_end(path: Path, size: int) -> int:
    """The offset after the last newline."""
    with open(path, "rb") as handle:
        end = size
        while end > 0:
            start = max(0, end - 65536)
            handle.seek(start)
            found = handle.read(end - start).rfind(b"\n")
            if found >= 0:
                return start + found + 1
            end = start
    return 0


class Tailer:
    """Follows the journal across processes and UTC days."""

    def __init__(
        self,
        directory: Path,
        *,
        start: Literal["end", "begin"] = "end",
        clock: Clock | None = None,
    ) -> None:
        self.directory = Path(directory)
        self._clock = clock or SystemClock()
        self._cursors: dict[str, tuple[int, int]] = {}  # day -> (inode, offset)
        # Days before this are finished. "" = none yet.
        self._floor = self._yesterday() if start == "end" else ""
        if start == "end":
            for day in self._watched():
                try:
                    path = self.directory / f"{day}.jsonl"
                    info = path.stat()
                    self._cursors[day] = (info.st_ino, _complete_end(path, info.st_size))
                except OSError:
                    continue

    def _yesterday(self) -> str:
        today = date.fromisoformat(_day_of(iso(clock=self._clock)))
        return (today - timedelta(days=1)).isoformat()

    def _watched(self) -> list[str]:
        try:
            return [day for day in _days(self.directory) if day >= self._floor]
        except OSError:
            return []

    def poll(self) -> list[Event]:
        """The complete new lines since the last poll, oldest day first."""
        # Yesterday stays watched: a writer may finish a line just after midnight. The floor
        # moves only after this poll, so a tailer that slept for days still reads them all.
        floor = max(self._floor, self._yesterday())  # never back, even if the clock does
        events: list[Event] = []
        for day in self._watched():
            try:
                events += self._poll_day(day)
            except OSError as error:
                _log().debug("cannot read the journal of %s: %s", day, error)
        self._floor = floor
        self._cursors = {d: c for d, c in self._cursors.items() if d >= floor}
        return events

    def _poll_day(self, day: str) -> list[Event]:
        inode, offset = self._cursors.get(day, (None, 0))
        with open(self.directory / f"{day}.jsonl", "rb") as handle:
            info = os.fstat(handle.fileno())
            if info.st_ino != inode or info.st_size < offset:
                offset = 0  # a new, replaced or truncated file
            events = []
            handle.seek(offset)
            for raw in handle:
                if not raw.endswith(b"\n"):
                    break
                offset += len(raw)
                event = _event(raw, f"{day}:{offset}")
                if event is not None:
                    events.append(event)
        self._cursors[day] = (info.st_ino, offset)
        return events
