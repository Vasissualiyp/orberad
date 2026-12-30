"""Paging a session file of one JSON row per line without reading all of it. Cursors are
`b<end>@<tag>[.<reopen>]` for since= and `b<offset>` for before=."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterable
from typing import Any, BinaryIO, Protocol

from agentctl_core.harness.turns import Draft, RawPage, clamp
from agentctl_core.kernel.errors import NotFound, Refused

STEP, READ_BUDGET, MAX_LINE = 64 * 1024, 8 * 1024 * 1024, 4 * 1024 * 1024

Line = tuple[int, int, bytes]  # start, end (after the newline), the line without it
Row = tuple[int, int, dict[str, Any]]


class Assembler(Protocol):
    open_start: int | None  # where the open turn starts, even while it is empty (set by finish)

    def feed(self, row: dict[str, Any], start: int, end: int) -> None: ...

    def finish(self) -> list[Draft]: ...


Parse = Callable[[bytes], "dict[str, Any] | None"]  # None skips the line
Make = Callable[[], Assembler]


def table(value: Any) -> dict[str, Any]:
    """`value` when it is a table, else an empty one."""
    return value if isinstance(value, dict) else {}


def parse_object(line: bytes) -> dict[str, Any] | None:
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return row if isinstance(row, dict) else None


def tag(path: str) -> str:
    name = os.fsencode(os.path.basename(path))
    return hashlib.sha1(name).hexdigest()[:6]  # noqa: S324


def offset_of(turn_id: str) -> int:
    """The byte offset in `c:<offset>:<uuid8>` or `x:<offset>`."""
    found = re.fullmatch(r"[cx]:(\d+)(?::[\w-]+)?", turn_id or "")
    if not found:
        raise ValueError(f"bad turn id: {turn_id!r}")
    return int(found[1])


def _rows(lines: Iterable[Line], parse: Parse) -> list[Row]:
    out = []
    for start, end, line in lines:
        row = parse(line) if len(line) <= MAX_LINE else None
        if row is not None:
            out.append((start, end, row))
    return out


def _assemble(rows: list[Row], make: Make) -> tuple[list[Draft], int | None]:
    assembler = make()
    for start, end, row in rows:
        assembler.feed(row, start, end)
    return assembler.finish(), assembler.open_start  # finish() sets open_start


def _file_end(f: BinaryIO, size: int) -> int:
    """The offset after the last newline: a line still being written is read next time."""
    pos = size
    while pos > 0 and size - pos <= READ_BUDGET:
        step = min(STEP, pos)
        f.seek(pos - step)
        newline = f.read(step).rfind(b"\n")
        if newline >= 0:
            return pos - step + newline + 1
        pos -= step
    return 0


def _forward(f: BinaryIO, start: int, end: int) -> tuple[list[Line], int, bool]:
    """The complete lines of [start, end): (lines, where to read on, whether the budget ended)."""
    f.seek(start)
    lines: list[Line] = []
    buf, used, skip = b"", 0, False
    while used < READ_BUDGET and f.tell() < end:
        chunk = f.read(min(STEP, end - f.tell()))
        if not chunk:
            break
        used += len(chunk)
        if skip:  # inside a row too big to parse
            newline = chunk.find(b"\n")
            if newline < 0:
                continue
            skip, chunk = False, chunk[newline + 1 :]
        buf += chunk
        base, i = f.tell() - len(buf), 0
        while (newline := buf.find(b"\n", i)) >= 0:
            lines.append((base + i, base + newline + 1, buf[i:newline]))
            i = newline + 1
        buf = buf[i:]
        if len(buf) > MAX_LINE:
            buf, skip = b"", True
    reached = f.tell() if skip else f.tell() - len(buf)
    return lines, reached, reached < end


def _backward(
    f: BinaryIO, end: int, parse: Parse, make: Make, want: int
) -> tuple[list[Row], int, bool]:
    """Rows before byte `end`, read back until `want` turns, the start of the file or the budget:
    (rows, where an earlier read ends (0: nothing earlier), whether the budget ended)."""
    rows: list[Row] = []
    pending: list[bytes] = []  # the pieces of a row that starts before what was read, newest first
    pos, used, edge = end, 0, end
    while pos > 0 and used < READ_BUDGET:
        step = min(STEP, pos)
        pos -= step
        f.seek(pos)
        chunk = f.read(step)
        used += step
        if pos > 0 and b"\n" not in chunk:
            pending.append(chunk)
            continue
        data, pending = chunk + b"".join(reversed(pending)), []
        offset = pos
        if pos > 0:
            cut = data.index(b"\n") + 1
            pending, data, offset = [data[:cut]], data[cut:], pos + cut
        edge = offset
        lines = []
        for line in data.split(b"\n")[:-1]:
            lines.append((offset, offset + len(line) + 1, line))
            offset += len(line) + 1
        new = _rows(lines, parse)
        rows = new + rows
        if new and pos > 0 and len(_assemble(rows, make)[0]) >= want:
            break
    if pos == 0:
        return rows, 0, False
    # `edge == end` means only the tail of one huge row was seen: go on inside it, or never leave.
    return rows, edge if edge < end else pos, used >= READ_BUDGET


def _mark(drafts: list[Draft], name: str) -> list[Draft]:
    for d in drafts:
        d.meta["cursor_start"] = f"b{d.start}"
        d.meta["cursor_end"] = f"b{d.end}@{name}"
    return drafts


def _cursor(end: int, name: str, reopen: int | None = None) -> str:
    return f"b{end}@{name}" + (f".{reopen}" if reopen is not None and reopen < end else "")


def _since(f: BinaryIO, make: Make, parse: Parse, *, at: tuple, end: int, limit: int) -> RawPage:
    off, name, reopen, since = at
    lines, reached, partial = _forward(f, off if reopen is None else reopen, end)
    every, open_start = _assemble(_rows(lines, parse), make)
    # new turns, and the open one when a row after the cursor changed it
    drafts = [d for d in every if max(d.touched, d.end) > off]
    more = len(drafts) > limit
    drafts = _mark(drafts[:limit], name)
    if more:
        reached = drafts[-1].end
    cursor = _cursor(reached, name, None if partial or more else open_start)
    first = f"b{drafts[0].start}" if drafts else since
    return RawPage(drafts, cursor, first, partial=partial, more=more)


def _tail(
    f: BinaryIO, make: Make, parse: Parse, *, before: int | None, end: int, limit: int, name: str
) -> RawPage:
    stop = end if before is None else min(before, end)
    rows, resume, partial = _backward(f, stop, parse, make, limit + 1)
    drafts, open_start = _assemble(rows, make)
    # A turn that starts with the first row read may continue before it (unless it is all there is).
    if resume and len(drafts) > 1 and drafts[0].start == rows[0][0]:
        drafts = drafts[1:]
    truncated = resume > 0 or len(drafts) > limit
    drafts = _mark(drafts[-limit:], name)
    if before is None:
        cursor = _cursor(end, name, open_start)
    else:
        cursor = drafts[-1].meta["cursor_end"] if drafts else f"b{stop}"
    first = f"b{drafts[0].start if drafts else resume}"
    return RawPage(drafts, cursor, first, truncated_before=truncated, partial=partial)


def page(
    path: str, make: Make, parse: Parse, *, since: str | None, before: str | None, limit: int
) -> RawPage:
    """The turns after `since`, else the newest before `before`, else the newest. OSError if the
    file cannot be read."""
    limit, name = clamp(limit), tag(path)
    older = None
    if before and not since:
        found = re.fullmatch(r"b(\d+)", before)
        if not found:
            raise Refused("bad_request", "bad cursor")
        older = int(found[1])
    with open(path, "rb") as f:
        end = _file_end(f, os.fstat(f.fileno()).st_size)
        if since:
            found = re.fullmatch(r"b(\d+)(?:@([0-9a-f]+)(?:\.(\d+))?)?", since)
            # another source, another session file or a shorter one: serve the newest page
            if found and found[2] in (None, name) and int(found[1]) <= end:
                off = int(found[1])
                reopen = int(found[3]) if found[3] and int(found[3]) <= off else None
                at = (off, name, reopen, since)
                return _since(f, make, parse, at=at, end=end, limit=limit)
        raw = _tail(f, make, parse, before=older, end=end, limit=limit, name=name)
    raw.reset = bool(since)
    return raw


def locate(path: str, make: Make, parse: Parse, turn_id: str) -> tuple[Draft, list[Draft]]:
    """The turn and all turns from it on."""
    try:
        off = offset_of(turn_id)
    except ValueError:
        raise NotFound("turn not found") from None
    with open(path, "rb") as f:
        end = _file_end(f, os.fstat(f.fileno()).st_size)
        lines = _forward(f, min(off, end), end)[0]
    drafts = _mark(_assemble(_rows(lines, parse), make)[0], tag(path))
    found = next((d for d in drafts if d.id == turn_id), None)
    if found is None:
        raise NotFound("turn not found")
    return found, drafts


def around(path: str, make: Make, parse: Parse, turn_id: str, limit: int) -> RawPage:
    """A page with the turn in the middle: half of the limit before it, the rest from it on."""
    limit = clamp(limit)
    half = max(1, limit // 2)
    locate(path, make, parse, turn_id)
    off = offset_of(turn_id)
    newer = page(path, make, parse, since=f"b{off}", before=None, limit=max(1, limit - half))
    if off:
        older = page(path, make, parse, since=None, before=f"b{off}", limit=half)
        newer.drafts = older.drafts + newer.drafts
        newer.first, newer.truncated_before = older.first, older.truncated_before
        newer.partial = newer.partial or older.partial
    return newer
