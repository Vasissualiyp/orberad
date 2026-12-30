"""Paging of a session file, with a small assembler: one JSON row per line."""

from __future__ import annotations

import builtins
import json
import random
from pathlib import Path
from typing import Any

import pytest

from agentctl_core.harness import jsonl, tools, turns
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Agent

REC = Agent(key="claude-0123456789ab", host="box1", kind="claude")


class Lines:
    """{"id","role","text","tool"?,"result"?}; assistant rows with one id are one turn."""

    open_start: int | None = None

    def __init__(self) -> None:
        self.drafts: list[turns.Draft] = []
        self.tools: dict[str, tuple[turns.Draft, tools.DraftTool]] = {}

    def feed(self, row: dict[str, Any], start: int, end: int) -> None:
        if "result" in row:
            if row["result"] in self.tools:
                draft, tool = self.tools[row["result"]]
                tool.text, draft.touched = row["text"], end
            return
        last = self.drafts[-1] if self.drafts else None
        if not (last and last.key == row["id"] and row["role"] == "assistant"):
            last = turns.Draft(
                f"c:{start}:{row['id']}", "", row["role"], start=start, key=row["id"]
            )
            self.drafts.append(last)
        last.text += row.get("text", "")
        last.end = last.touched = end
        if "tool" in row:
            tool = tools.tool(row["tool"], "Bash", {"command": "ls"})
            last.tools.append(tool)
            self.tools[tool.id] = (last, tool)

    def finish(self) -> list[turns.Draft]:
        newest = turns.open_turn(self.drafts)
        self.open_start = newest.start if newest else None
        return self.drafts


def parse(line: bytes) -> dict[str, Any] | None:
    try:
        row = json.loads(line)
    except ValueError:
        return None
    return row if "id" in row or "result" in row else None


def row(i: Any, role: str = "assistant", text: str = "", **extra: Any) -> str:
    return json.dumps({"id": str(i), "role": role, "text": text or f"t{i}", **extra}) + "\n"


def write(path: Path, *rows: str, mode: str = "a") -> str:
    with path.open(mode) as f:
        f.write("".join(rows))
    return str(path)


def page(path: str, since: str | None = None, before: str | None = None, limit: int = 40):
    return jsonl.page(path, Lines, parse, since=since, before=before, limit=limit)


def ids(raw: turns.RawPage) -> list[str]:
    return [d.key for d in raw.drafts]


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "s.jsonl"


def test_since_returns_only_new(path: Path) -> None:
    file = write(path, row(1, "user"), row(2), row(3, "user"))
    first = page(file)
    assert ids(first) == ["1", "2", "3"] and first.first == "b0" and not first.truncated_before
    assert page(file, since=first.cursor).drafts == []
    write(path, row(4))
    assert ids(page(file, since=first.cursor)) == ["4"]


def test_open_turn_is_resent_only_when_changed(path: Path) -> None:
    file = write(path, row(1, "user"), row(2, tool="t1"))
    first = page(file)
    assert "." in first.cursor
    same = page(file, since=first.cursor)
    assert same.drafts == [] and same.cursor == first.cursor
    write(path, row(None, text="done", result="t1"))
    changed = page(file, since=first.cursor)
    assert ids(changed) == ["2"] and changed.drafts[0].tools[0].text == "done"
    assert page(file, since=changed.cursor).drafts == []


def test_poll_between_two_rows_does_not_split(path: Path) -> None:
    file = write(path, row(1, "user"), row(2, text="a"))
    first = page(file)
    write(path, row(2, text="b"))
    after = page(file, since=first.cursor)
    assert [(d.id, d.text) for d in after.drafts] == [(first.drafts[1].id, "ab")]


@pytest.mark.parametrize("cursor", ["b0@ffffff", "s0123456789ab", "q3@abc.1", "b99999999", "junk"])
def test_foreign_cursor_resets(path: Path, cursor: str) -> None:
    raw = page(write(path, row(1, "user"), row(2)), since=cursor)
    assert raw.reset and ids(raw) == ["1", "2"]


def test_shorter_file_resets(path: Path) -> None:
    file = write(path, row(1, "user"), row(2, "user"))
    cursor = page(file).cursor
    write(path, row(3, "user"), mode="w")
    raw = page(file, since=cursor)
    assert raw.reset and ids(raw) == ["3"]


def test_truncated_last_line_waits(path: Path) -> None:
    half = row(2, "user")
    file = write(path, row(1, "user"), half[:10])
    first = page(file)
    assert ids(first) == ["1"]
    write(path, half[10:])
    assert ids(page(file, since=first.cursor)) == ["2"]


def test_bad_before_cursor(path: Path) -> None:
    with pytest.raises(Refused):
        page(write(path, row(1, "user")), before="x")
    with pytest.raises(OSError):
        page(str(path) + ".none")


@pytest.mark.parametrize("seed", range(6))
def test_before_pages_cover_everything_once(path: Path, seed: int) -> None:
    rng = random.Random(seed)
    rows = []
    for i in range(120):
        size = rng.choice([1, 40, 700, 70_000 if i % 9 == 0 else 5])
        for _ in range(rng.choice([1, 1, 3])):
            rows.append(row(i, rng.choice(["assistant"]) if i % 4 else "user", "x" * size))
            if i % 4 == 0:
                break
    file = write(path, *rows)
    raw = page(file, limit=rng.randint(1, 9))
    seen = ids(raw)
    while raw.truncated_before:
        raw = page(file, before=raw.first, limit=rng.randint(1, 9))
        seen = ids(raw) + seen
    assert seen == [str(i) for i in range(120)]


def test_first_and_cursor_are_valid(path: Path) -> None:
    file = write(path, *[row(i, "user") for i in range(10)])
    tail = page(file, limit=3)
    older = page(file, before=tail.first, limit=3)
    assert ids(older) == ["4", "5", "6"]
    assert ids(page(file, since=older.cursor)) == ["7", "8", "9"]
    assert page(file, since=tail.cursor).drafts == []


def test_since_is_paged_with_more(path: Path) -> None:
    file = write(path, row(0, "user"))
    cursor = page(file).cursor
    write(path, *[row(i, "user") for i in range(1, 8)])
    seen: list[str] = []
    while True:
        raw = page(file, since=cursor, limit=3)
        seen, cursor = seen + ids(raw), raw.cursor
        if not raw.more:
            break
    assert seen == [str(i) for i in range(1, 8)]


@pytest.fixture
def read(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    total = [0]

    class Counted:
        def __init__(self, file: Any) -> None:
            self.file = file

        def __getattr__(self, name: str) -> Any:
            return getattr(self.file, name)

        def __enter__(self) -> Counted:
            return self

        def __exit__(self, *exc: object) -> None:
            self.file.close()

        def read(self, n: int) -> bytes:
            data = self.file.read(n)
            total[0] += len(data)
            return data

    monkeypatch.setattr(jsonl, "open", lambda *a: Counted(builtins.open(*a)), raising=False)  # noqa: SIM115
    return total


def test_tail_of_a_50mb_file_reads_little(path: Path, read: list[int]) -> None:
    file = write(path, *[row(i, "user", "y" * 1000) for i in range(48_000)])
    assert path.stat().st_size > 50_000_000
    tail = page(file)
    assert len(tail.drafts) == 40 and read[0] <= 1024 * 1024
    read[0] = 0
    assert page(file, since=tail.cursor).drafts == [] and read[0] <= 256 * 1024


def test_back_paging_stops_at_8mb_and_continues(path: Path, read: list[int]) -> None:
    noise = json.dumps({"skip": "z" * 1000}) + "\n"
    file = write(path, row(1, "user"), noise * 10_000, row(2, "user"))
    raw = page(file)
    assert ids(raw) == ["2"] and raw.partial and raw.truncated_before
    assert read[0] <= jsonl.READ_BUDGET + 3 * jsonl.STEP
    seen = ids(raw)
    for _ in range(4):
        if not raw.truncated_before:
            break
        read[0] = 0
        raw = page(file, before=raw.first)
        seen = ids(raw) + seen
        assert read[0] <= jsonl.READ_BUDGET + 3 * jsonl.STEP
    assert seen == ["1", "2"] and not raw.truncated_before


def test_huge_row_is_skipped(path: Path) -> None:
    file = write(path, row(1, "user"))
    cursor = page(file).cursor
    write(path, row(2, "user", "h" * (jsonl.MAX_LINE + 10)), row(3, "user"))
    assert ids(page(file)) == ["1", "3"]
    assert ids(page(file, since=cursor)) == ["3"]


def test_row_bigger_than_the_budget_does_not_stall(path: Path) -> None:
    file = write(path, row(1, "user"), "h" * (jsonl.READ_BUDGET + 100) + "\n", row(2, "user"))
    raw, seen = page(file), []
    for _ in range(5):
        seen = ids(raw) + seen
        if not raw.truncated_before:
            break
        raw = page(file, before=raw.first)
    assert seen == ["1", "2"]


def test_around_and_locate(path: Path) -> None:
    file = write(path, *[row(i, "user") for i in range(20)])
    target = page(file).drafts[10].id
    raw = jsonl.around(file, Lines, parse, target, 6)
    assert ids(raw) == ["7", "8", "9", "10", "11", "12"] and raw.truncated_before and raw.more
    assert ids(page(file, since=raw.cursor, limit=2)) == ["13", "14"]
    found, rest = jsonl.locate(file, Lines, parse, target)
    assert found.key == "10" and len(rest) == 10
    start = jsonl.around(file, Lines, parse, page(file).drafts[0].id, 4)
    assert ids(start) == ["0", "1"] and not start.truncated_before
    for bad in ("c:5:zz", "nope", "c:999999:x"):
        with pytest.raises(NotFound):
            jsonl.around(file, Lines, parse, bad, 6)


def test_offset_and_tag() -> None:
    assert jsonl.offset_of("c:12:ab-cd") == 12 and jsonl.offset_of("x:7") == 7
    with pytest.raises(ValueError):
        jsonl.offset_of("o:msg")
    assert jsonl.tag("/a/s.jsonl") == jsonl.tag("/b/s.jsonl") != jsonl.tag("/a/t.jsonl")


def respond(raw: turns.RawPage, since: str | None = None, before: str | None = None):
    return turns.respond(REC, raw, since=since, before=before)


def test_page_cap_drops_oldest_on_tail_and_newest_on_since(path: Path) -> None:
    file = write(path, row(0, "user"))
    cursor = page(file).cursor
    write(path, *[row(i, "user", "w" * 7900) for i in range(1, 60)])

    tail = respond(page(file, limit=100))
    assert len(tail.turns) < 40 and tail.truncated_before and not tail.more
    assert [t.seq for t in tail.turns] == list(range(1, len(tail.turns) + 1))
    older = page(file, before=tail.first, limit=100)
    assert int(older.drafts[-1].key) == int(tail.turns[0].id.split(":")[2]) - 1

    since, seen = cursor, []
    for _ in range(5):
        got = respond(page(file, since=since, limit=100), since=since)
        seen += [int(t.id.split(":")[2]) for t in got.turns]
        since = got.cursor
        if not got.more:
            break
    assert seen == list(range(1, 60))


def test_one_huge_turn_is_shrunk(path: Path) -> None:
    rows = [row(1, "user")] + [row(2, text="v" * 100, tool=f"t{i}") for i in range(200)]
    rows += [row(None, text=("o" * 500 + "\n") * 30, result=f"t{i}") for i in range(200)]
    got = respond(page(write(path, *rows), limit=1))
    [turn] = got.turns
    assert len(turn.text) == 2000 and turn.text_truncated
    assert turn.tools[0].input == {} and turn.tools[0].output.tail == ""
