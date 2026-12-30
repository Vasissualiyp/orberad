"""A line cut short (a full disk, a killed writer) does not swallow the next one."""

import os

import pytest

from agentctl_core.kernel.errors import StoreError
from agentctl_core.kernel.journal import Journal, Tailer
from agentctl_core.kernel.types import Event

TS = "2030-01-01T00:00:00+00:00"


def _names(journal: Journal) -> list[str]:
    return [event.name for _, event in journal.read("2030-01-01")]


def test_an_append_after_a_short_write_starts_a_line_of_its_own(tmp_path, monkeypatch) -> None:
    journal = Journal(tmp_path)
    journal.append(Event("a.one", ts=TS))
    tailer = Tailer(tmp_path, start="begin")
    real = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: real(fd, data[: len(data) // 2]))
    with pytest.raises(StoreError, match="short write"):
        journal.append(Event("a.two", ts=TS))
    monkeypatch.setattr(os, "write", real)
    journal.append(Event("a.three", ts=TS))
    journal.append(Event("a.four", ts=TS))
    assert _names(journal) == ["a.one", "a.three", "a.four"]
    assert [e.name for e in tailer.poll()] == ["a.one", "a.three", "a.four"]
    assert b"\n\n" not in (tmp_path / "2030-01-01.jsonl").read_bytes()
