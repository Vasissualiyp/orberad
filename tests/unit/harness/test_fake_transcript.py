from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from agentctl_core.harness.fake import HARNESS, log
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Agent, TurnPage


@pytest.fixture
def rec(tmp_path: Path) -> Agent:
    (tmp_path / "fake.jsonl").touch()
    return Agent(key="fake-0123456789ab", host="box1", kind="fake", run_dir=str(tmp_path))


def add(rec: Agent, turn: str, text: str, *, role: str = "assistant", final: bool = True) -> None:
    row = {"id": turn, "ts": "2030-01-01T00:00:00+00:00", "role": role, "text": text}
    log.append(f"{rec.run_dir}/fake.jsonl", {**row, "final": final})


def ids(page: TurnPage) -> list[str]:
    return [turn.id for turn in page.turns]


def test_empty_and_missing(rec: Agent, tmp_path: Path) -> None:
    page = HARNESS.transcript(rec)
    assert (page.turns, page.cursor, page.source) == ((), "b0", "fake")
    with pytest.raises(NotFound):
        HARNESS.transcript(Agent(key=rec.key, host="box1", kind="fake"))
    (tmp_path / "fake.jsonl").unlink()
    # a new agent has not written its log yet: its conversation is empty, not missing
    page = HARNESS.transcript(rec)
    assert (page.turns, page.cursor, page.reset) == ((), "b0", False)
    assert HARNESS.transcript(rec, "b0").turns == ()
    # one that ended without a log has none to show
    with pytest.raises(NotFound):
        HARNESS.transcript(dataclasses.replace(rec, state="dead"))


def test_newest_then_since(rec: Agent) -> None:
    add(rec, "t1", "hi", role="user")
    add(rec, "t2", "reply: hi")
    page = HARNESS.transcript(rec)
    assert ids(page) == ["t1", "t2"]
    assert [t.seq for t in page.turns] == [1, 2]
    assert [t.role for t in page.turns] == ["user", "assistant"]
    assert HARNESS.transcript(rec, page.cursor).turns == ()
    add(rec, "t3", "more", role="user")
    assert ids(HARNESS.transcript(rec, page.cursor)) == ["t3"]


def test_open_turn_is_sent_again(rec: Agent) -> None:
    add(rec, "t1", "q", role="user")
    add(rec, "t2", "rep", final=False)
    page = HARNESS.transcript(rec)
    again = HARNESS.transcript(rec, page.cursor)
    assert [(t.id, t.text) for t in again.turns] == [("t2", "rep")]
    add(rec, "t2", "reply", final=True)
    update = HARNESS.transcript(rec, page.cursor)
    assert [(t.id, t.text) for t in update.turns] == [("t2", "reply")]
    assert HARNESS.transcript(rec, update.cursor).turns == ()


@pytest.mark.parametrize("cursor", ["b99999", "b3", "x", "", "b-1", "b" + "9" * 40])
def test_cursor_that_does_not_fit(rec: Agent, cursor: str) -> None:
    add(rec, "t1", "a")
    for page in (HARNESS.transcript(rec, cursor), HARNESS.transcript(rec, before=cursor)):
        assert page.reset and ids(page) == ["t1"]


def test_paging(rec: Agent) -> None:
    for number in range(1, 6):
        add(rec, f"t{number}", str(number))
    newest = HARNESS.transcript(rec, limit=2)
    assert ids(newest) == ["t4", "t5"] and newest.truncated_before
    older = HARNESS.transcript(rec, limit=2, before=newest.first)
    assert ids(older) == ["t2", "t3"] and older.truncated_before
    oldest = HARNESS.transcript(rec, limit=2, before=older.first)
    assert ids(oldest) == ["t1"] and not oldest.truncated_before


def test_since_in_steps(rec: Agent) -> None:
    for number in range(1, 6):
        add(rec, f"t{number}", str(number))
    cursor, seen = "b0", []
    for _ in range(5):
        page = HARNESS.transcript(rec, cursor, limit=2)
        seen += ids(page)
        cursor = page.cursor
        if not page.more:
            break
    assert seen == ["t1", "t2", "t3", "t4", "t5"]


def test_text_is_redacted_and_capped(rec: Agent) -> None:
    add(rec, "t1", "token=hunter2 " + "x" * 9000)
    [turn] = HARNESS.transcript(rec).turns
    assert "hunter2" not in turn.text
    assert len(turn.text) == 8000 and turn.text_truncated
