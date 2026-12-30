from __future__ import annotations

import os
from pathlib import Path

from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.types import Event
from agentctl_core.timeline.journal import Cursor, read_new

DAY = "2026-01-02"


def write(directory: Path, n: int, ts: str = f"{DAY}T10:00:00+00:00", name: str = "x.a.b") -> None:
    Journal(directory).append(Event(name, {"n": n}, ts=ts))


def numbers(events: list[Event]) -> list[int]:
    return [e.data["n"] for e in events]


def take(directory: Path, cursors: dict, **kwargs) -> tuple[list[int], dict, set]:
    events, moved, dropped = read_new(directory, cursors, **kwargs)
    return numbers(events), {**cursors, **moved}, dropped


def test_only_new_lines_and_ids_of_the_journal(tmp_path: Path) -> None:
    write(tmp_path, 1)
    events, moved, _ = read_new(tmp_path, {})
    assert numbers(events) == [1] and events[0].id == f"{DAY}:{moved[DAY].offset}"
    write(tmp_path, 2)
    got, cursors, dropped = take(tmp_path, moved)
    assert got == [2] and not dropped
    assert read_new(tmp_path, cursors) == ([], {}, set())


def test_a_partial_last_line_waits_and_completes(tmp_path: Path) -> None:
    write(tmp_path, 1)
    path = tmp_path / f"{DAY}.jsonl"
    line = path.read_bytes()
    with path.open("ab") as handle:
        handle.write(line[:20])
    got, cursors, _ = take(tmp_path, {})
    assert got == [1] and cursors[DAY].offset == len(line)
    assert read_new(tmp_path, cursors) == ([], {}, set())
    with path.open("ab") as handle:
        handle.write(line[20:])
    assert take(tmp_path, cursors)[0] == [1]


def test_torn_and_foreign_lines_are_skipped_and_passed(tmp_path: Path) -> None:
    write(tmp_path, 1)
    path = tmp_path / f"{DAY}.jsonl"
    with path.open("ab") as handle:
        handle.write(b'{"v":1,"na\n')
    write(tmp_path, 2)
    with path.open("ab") as handle:
        handle.write(b"not json\n[1]\n")
    got, cursors, _ = take(tmp_path, {})
    assert got == [1, 2] and cursors[DAY].offset == path.stat().st_size
    assert read_new(tmp_path, cursors) == ([], {}, set())


def test_midnight_starts_a_new_day_and_the_old_one_is_finished_first(tmp_path: Path) -> None:
    clock = FakeClock(1_767_398_399.999)  # 2026-01-02T23:59:59.999Z
    journal = Journal(tmp_path, clock=clock)
    journal.append(Event("x.a.b", {"n": 1}))
    _, cursors, _ = take(tmp_path, {})
    journal.append(Event("x.a.b", {"n": 2}))
    clock.advance(1)
    journal.append(Event("x.a.b", {"n": 3}))
    got, cursors, _ = take(tmp_path, cursors)
    assert got == [2, 3] and sorted(cursors) == ["2026-01-02", "2026-01-03"]


def test_a_replaced_or_shrunk_file_is_read_again(tmp_path: Path) -> None:
    write(tmp_path, 1)
    write(tmp_path, 2)
    _, cursors, _ = take(tmp_path, {})
    path = tmp_path / f"{DAY}.jsonl"
    first = path.read_bytes().splitlines(keepends=True)[0]
    os.truncate(path, len(first))
    got, after, dropped = take(tmp_path, cursors)
    assert got == [1] and dropped == {DAY} and after[DAY].offset == len(first)
    other = tmp_path / "new"
    other.write_bytes(path.read_bytes() * 3)
    other.replace(path)
    got, _, dropped = take(tmp_path, after)
    assert got == [1, 1, 1] and dropped == {DAY}


def test_an_emptied_day_is_dropped_with_a_cursor_at_zero(tmp_path: Path) -> None:
    write(tmp_path, 1)
    _, cursors, _ = take(tmp_path, {})
    os.truncate(tmp_path / f"{DAY}.jsonl", 0)
    events, moved, dropped = read_new(tmp_path, cursors)
    assert not events and dropped == {DAY} and moved[DAY].offset == 0


def test_a_deleted_day_gets_no_cursor(tmp_path: Path) -> None:
    gone = Cursor("2025-12-01", 10, 1, 10)
    write(tmp_path, 1)
    events, moved, dropped = read_new(tmp_path, {gone.day: gone})
    assert numbers(events) == [1] and list(moved) == [DAY] and not dropped


def test_limits_stop_and_the_next_call_resumes(tmp_path: Path) -> None:
    for n in range(5):
        write(tmp_path, n)
    write(tmp_path, 5, ts="2026-01-03T10:00:00+00:00")
    got, cursors, _ = take(tmp_path, {}, max_lines=2)
    assert got == [0, 1]
    got, cursors, _ = take(tmp_path, cursors, max_bytes=1)
    assert got == [2]
    assert take(tmp_path, cursors)[0] == [3, 4, 5]


def test_days_before_since_are_skipped(tmp_path: Path) -> None:
    write(tmp_path, 1)
    write(tmp_path, 2, ts="2026-01-03T10:00:00+00:00")
    assert take(tmp_path, {}, since_day="2026-01-03")[0] == [2]


def test_equal_times_keep_write_order(tmp_path: Path) -> None:
    for n in range(30):
        write(tmp_path, n)
    assert take(tmp_path, {})[0] == list(range(30))
