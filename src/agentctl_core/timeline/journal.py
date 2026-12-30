"""Read what the journal gained since the last look, by cursors that the caller keeps."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.types import Event

_CHUNK = 65536


@dataclass(frozen=True)
class Cursor:
    day: str  # "YYYY-MM-DD"
    offset: int  # byte offset after the last complete line read
    inode: int
    size: int  # file size when that line was read


def complete_end(path: Path, floor: int, size: int) -> int:
    """The offset after the last newline between `floor` and `size`, else `floor`."""
    with open(path, "rb") as handle:
        end = size
        while end > floor:
            start = max(floor, end - _CHUNK)
            handle.seek(start)
            found = handle.read(end - start).rfind(b"\n")
            if found >= 0:
                return start + found + 1
            end = start
    return floor


def replaced(cursor: Cursor, inode: int, size: int) -> bool:
    """Whether the file is no longer the one the cursor was taken in."""
    return cursor.inode != inode or size < cursor.offset


def read_new(
    directory: Path,
    cursors: Mapping[str, Cursor],
    *,
    max_lines: int = 20_000,
    max_bytes: int = 8_000_000,
    since_day: str | None = None,
) -> tuple[list[Event], dict[str, Cursor], set[str]]:
    """(events in file order, new cursors of the days that moved, days to drop and read again).

    `max_lines` counts the events returned. A day that is gone simply gets no cursor.
    """
    journal = Journal(directory)
    events: list[Event] = []
    moved: dict[str, Cursor] = {}
    dropped: set[str] = set()
    used = 0
    for day in journal.days():
        if len(events) >= max_lines or used >= max_bytes:
            break
        if since_day and day < since_day:
            continue
        path = journal.directory / f"{day}.jsonl"
        cursor = cursors.get(day)
        try:
            info = path.stat()
            again = cursor is not None and replaced(cursor, info.st_ino, info.st_size)
            offset = 0 if cursor is None or again else cursor.offset
            # Lines that are not events move the cursor too, or they would stay "new" forever.
            end = complete_end(path, offset, info.st_size)
            stop = offset
            for after, event in journal.read(day, offset):
                events.append(event)
                stop = after
                if len(events) >= max_lines or used + after - offset >= max_bytes:
                    break
            else:
                stop = max(stop, end)
        except OSError:
            continue
        used += stop - offset
        if again:
            dropped.add(day)
        if cursor is None or again or stop != offset:
            moved[day] = Cursor(day, stop, info.st_ino, info.st_size)
    return events, moved, dropped
