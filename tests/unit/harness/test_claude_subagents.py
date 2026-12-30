from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentctl_core.harness.claude import HARNESS, subagents
from agentctl_core.model.types import Agent

NOW = 1_900_000_000.0
SESSION = "11111111-2222-4333-8444-555555555555"


def user(content: object) -> dict:
    return {"type": "user", "message": {"role": "user", "content": content}}


def assistant(*blocks: dict, stop: str | None = None, **extra: object) -> dict:
    message = {"role": "assistant", "content": list(blocks), "stop_reason": stop}
    return {"type": "assistant", "message": message, **extra}


def said(text: str) -> dict:
    return {"type": "text", "text": text}


def call(name: str = "Bash") -> dict:
    return {"type": "tool_use", "id": "t1", "name": name, "input": {}}


RESULT = user([{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}])


class Session:
    def __init__(self, root: Path) -> None:
        self.path = root / f"{SESSION}.jsonl"
        self.path.write_text("")
        self.subs = root / SESSION / "subagents"
        self.subs.mkdir(parents=True)
        self.rec = Agent(
            key="claude-0123456789ab", host="box1", kind="claude", transcript_path=str(self.path)
        )

    def add(self, name: str, *rows: dict, age: float = 10, meta: dict | None = None) -> Path:
        path = self.subs / f"agent-{name}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        os.utime(path, (NOW - age, NOW - age))
        if meta is not None:
            (self.subs / f"agent-{name}.meta.json").write_text(json.dumps(meta))
        return path

    def states(self) -> dict[str, str]:
        return {i.id: i.state for i in subagents.list_for(self.rec, NOW)}


@pytest.fixture
def session(tmp_path: Path) -> Session:
    subagents._cache.clear()
    return Session(tmp_path)


def test_fields(session: Session) -> None:
    meta = {"description": "Look\nabout", "agentType": "Explore", "model": "claude-demo-1"}
    prompt = user("Find the\n  files")
    session.add("a1", prompt, assistant(said("two files"), stop="end_turn"), meta=meta)
    [info] = subagents.list_for(session.rec, NOW)
    assert (info.id, info.state, info.title, info.model) == (
        "a1",
        "done",
        "Look about",
        "claude-demo-1",
    )
    assert (info.prompt, info.last_output) == ("Find the files", "two files")
    assert info.transcript_path.endswith("agent-a1.jsonl")
    assert info.last_event_at.startswith("2030-") and info.started_at


@pytest.mark.parametrize(
    ("rows", "age", "state"),
    [
        ((assistant(call(), stop="tool_use"),), 500, "working"),  # a long tool writes nothing
        ((assistant(call()), RESULT), 500, "working"),
        ((assistant(said("thinking aloud")),), 30, "working"),
        ((assistant(said("thinking aloud")),), 120, "done"),
        ((assistant(said("done"), stop="end_turn"),), 1, "done"),
        ((assistant(call("SubagentHandback")), RESULT), 1, "done"),
        ((assistant(said("no"), isApiErrorMessage=True, apiError="rate_limit"),), 1, "error"),
        ((user("go"),), 5, "working"),
    ],
)
def test_state_from_the_file(session: Session, rows: tuple, age: float, state: str) -> None:
    session.add("a1", *rows, age=age)
    assert session.states() == {"a1": state}
    if state == "error":
        assert subagents.list_for(session.rec, NOW)[0].attention == "rate_limit"


def test_finished_ones_leave(session: Session) -> None:
    done = assistant(said("x"), stop="end_turn")
    session.add("fresh", done, age=500)
    session.add("lingered", done, age=700)
    session.add("busy", assistant(call()), age=3600)
    session.add("old", assistant(call()), age=7 * 3600)
    assert session.states() == {"fresh": "done", "busy": "working"}


def test_the_cap_keeps_working_ones(session: Session) -> None:
    for n in range(25):
        session.add(f"done{n:02}", assistant(said("x"), stop="end_turn"), age=10 + n)
    session.add("busy", assistant(call()), age=4000)
    states = session.states()
    assert len(states) == 20 and states["busy"] == "working"
    assert "done00" in states and "done24" not in states


def test_noise_and_broken_files(session: Session) -> None:
    path = session.add("a1", assistant(said("end"), stop="end_turn"))
    with path.open("a") as handle:
        handle.write('{"type":"api-request","message":{"role":"user","content":"x"}}\n{"broken\n')
    os.utime(path, (NOW, NOW))
    session.add("empty", age=5, meta={})
    (session.subs / "agent-dir.jsonl").mkdir()
    (session.subs / "agent-a1.meta.json").write_text("{")
    (session.subs / "notes.txt").write_text("x")
    os.utime(session.subs / "agent-dir.jsonl", (NOW, NOW))
    assert session.states() == {"a1": "done", "empty": "working"}


def test_a_giant_last_row_widens_the_read(session: Session) -> None:
    session.add("a1", user("go"), assistant(said("y" * 200_000), stop="end_turn"))
    [info] = subagents.list_for(session.rec, NOW)
    assert info.state == "done" and len(info.last_output) == 800


def test_long_ids_are_cut(session: Session) -> None:
    session.add("a" * 70, user("go"))
    assert list(session.states()) == ["a" * 48]


def test_parsed_once_while_unchanged(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    session.add("a1", user("go"))
    subagents.list_for(session.rec, NOW)
    monkeypatch.setattr(subagents, "_read", lambda path, size: pytest.fail("read again"))
    assert session.states() == {"a1": "working"}


def test_found_by_session_id(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    home = session.path.parent
    project = home / "projects" / "demo"
    project.mkdir(parents=True)
    (project / f"{SESSION}.jsonl").write_text("")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    rec = Agent(key="claude-0123456789ab", host="box1", kind="claude", session_id=SESSION)
    assert subagents.source(rec) == str(project / f"{SESSION}.jsonl")
    assert subagents.source(Agent(key=rec.key, host="box1", kind="claude", session_id="*")) is None


def test_harness_method(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    assert HARNESS.subagents(session.rec) == ()
    path = session.add("a1", user("go"))
    sub = Agent(key="claude-sub-a1", host="box1", kind="claude", transcript_path=str(path))
    assert HARNESS.subagents(sub) == ()
    monkeypatch.setattr(subagents, "list_for", lambda rec, now: 1 / 0)
    assert HARNESS.subagents(session.rec) == ()
