"""Synthetic rollout files: the shapes of Codex's rows with invented content."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentctl_core.harness.codex import HARNESS
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Agent

SESSION = "11111111-2222-4333-8444-555555555555"
STAMP = "2026-01-02T03:04:05.000Z"


def row(kind: str, **payload: Any) -> dict:
    return {"timestamp": STAMP, "type": kind, "payload": payload}


def item(kind: str, **payload: Any) -> dict:
    return row("response_item", type=kind, **payload)


def message(role: str, text: str) -> dict:
    kind = "output_text" if role == "assistant" else "input_text"
    return item("message", role=role, content=[{"type": kind, "text": text}])


def result(call: str, output: str, code: int) -> dict:
    body = json.dumps({"output": output, "exit_code": code, "wall_time_seconds": 0.1})
    blocks = [{"type": "input_text", "text": "Script completed"}]
    blocks.append({"type": "input_text", "text": body})
    return item("custom_tool_call_output", call_id=call, output=blocks)


SCRIPT = 'text(await tools.exec_command({cmd:"ls demo"}))'
PATCH = "*** Begin Patch\n*** Add File: notes.txt\n+hello\n*** End Patch"
ROWS = [
    row("session_meta", id=SESSION),
    row("turn_context", cwd="/home/alice/src/demo-project"),
    row("world_state", full=True),
    message("developer", "be brief"),
    message("user", "list the files"),
    item("reasoning", summary=[{"type": "summary_text", "text": "Looking."}]),
    item("custom_tool_call", name="exec", call_id="c1", input=SCRIPT),
    result("c1", "a.txt\nb.txt", 2),
    message("assistant", "Two files."),
    item("function_call", name="shell", call_id="c2", arguments='{"command": "true"}'),
    item("function_call_output", call_id="c2", output="done"),
    item("custom_tool_call", name="apply_patch", call_id="c3", input=PATCH),
    row("event_msg", type="token_count", info={"last_token_usage": {"output_tokens": 7}}),
    row(
        "event_msg",
        type="task_complete",
        error={"message": "Out of usage", "codex_error_info": "usage_limit_exceeded"},
    ),
]


def write(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows))
    return path


def record(path: Path | None = None, **fields: Any) -> Agent:
    return Agent(
        key="codex-0123456789ab",
        host="box1",
        kind="codex",
        transcript_path=str(path) if path else None,
        **fields,
    )


def test_turns_and_tools(tmp_path: Path) -> None:
    page = HARNESS.transcript(record(write(tmp_path / "r.jsonl", ROWS)))
    assert [t.role for t in page.turns] == [
        "event",
        "user",
        "assistant",
        "assistant",
        "assistant",
        "event",
    ]
    first, second, third = page.turns[2:5]
    assert first.thinking == "Looking."
    tool = first.tools[0]
    assert tool.summary == "$ ls demo"
    assert tool.output.is_error and "a.txt" in tool.output.head
    assert second.text == "Two files." and second.tools[0].output.head == "done"
    assert third.tools[0].summary.startswith("apply_patch") and third.tools[0].output is None
    assert third.meta["tokens_out"] == 7
    assert page.turns[-1].marker == "limit" and page.turns[-1].text == "Out of usage"
    assert all(t.id.startswith("x:") for t in page.turns)


def test_cursors_paging_and_around(tmp_path: Path) -> None:
    path = write(tmp_path / "r.jsonl", ROWS[:5])
    rec = record(path)
    page = HARNESS.transcript(rec)
    assert HARNESS.transcript(rec, page.cursor).turns == ()
    write(path, ROWS)
    newer = HARNESS.transcript(rec, page.cursor)
    assert not newer.reset and next(t.role for t in newer.turns) == "assistant"
    tail = HARNESS.transcript(rec, limit=2)
    older = HARNESS.transcript(rec, limit=10, before=tail.first)
    assert len(older.turns) + len(tail.turns) == 6
    wanted = older.turns[1]
    around = HARNESS.transcript(rec, limit=3, around=wanted.id)
    assert wanted.id in [t.id for t in around.turns]


def test_tool_output(tmp_path: Path) -> None:
    rec = record(write(tmp_path / "r.jsonl", ROWS))
    ref = HARNESS.transcript(rec).turns[2].tools[0].output.full_ref
    full = HARNESS.tool_output(rec, ref)
    assert full["text"] == "a.txt\nb.txt" and full["bytes"] == 11 and not full["truncated"]
    for bad in ("x:0/none", "nonsense", ""):
        with pytest.raises(NotFound):
            HARNESS.tool_output(rec, bad)


def test_the_file_is_found_by_session_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    name = f"rollout-2026-01-02T03-04-05-{SESSION}.jsonl"
    write(tmp_path / "sessions" / "2026" / "01" / "02" / name, ROWS)
    page = HARNESS.transcript(record(session_id=SESSION))
    assert page.source == "transcript" and len(page.turns) == 6
    with pytest.raises(NotFound):
        HARNESS.transcript(record(session_id="../x"))
