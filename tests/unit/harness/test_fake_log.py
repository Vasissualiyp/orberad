from __future__ import annotations

from pathlib import Path

import pytest

from agentctl_core.harness.fake import log


def test_round_trip(tmp_path: Path) -> None:
    path = str(tmp_path / "log.jsonl")
    rows = [{"id": "t1", "text": "a\nb ü \ud800"}, {"id": "t2", "text": "c"}]
    for row in rows:
        log.append(path, row)
    found, end = log.read(path)
    assert [row.data for row in found] == rows
    assert found[0].start == 0 and found[0].end == found[1].start
    assert end == found[1].end == Path(path).stat().st_size
    assert Path(path).stat().st_mode & 0o777 == 0o600


def test_half_written_and_bad_lines(tmp_path: Path) -> None:
    path = tmp_path / "log.jsonl"
    path.write_text('garbage\n[1]\n{"text": "no id"}\n{"id": "t1"}\n{"id": "t2"')
    found, end = log.read(str(path))
    assert [row.data["id"] for row in found] == ["t1"]
    assert end == path.read_text().rindex("\n") + 1


def test_missing(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        log.read(str(tmp_path / "none"))
