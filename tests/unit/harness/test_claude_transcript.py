"""Claude session files made of synthetic rows, read through the harness."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentctl_core.harness.claude import HARNESS
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Agent, Permission

SESSION = "11111111-2222-4333-8444-555555555555"
TS = "2030-01-01T10:00:00.000Z"
HIDDEN = "‹file contents hidden›"


class Rows:
    def __init__(self, root: Path) -> None:
        self.path = root / f"{SESSION}.jsonl"
        self.path.write_text("")
        self.dir = root / SESSION
        self.count = 0

    def add(self, kind: str, **fields: object) -> None:
        self.count += 1
        row = {"type": kind, "uuid": f"{self.count:08d}-u", "timestamp": TS, **fields}
        with self.path.open("a") as handle:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")

    def user(self, content: object, **fields: object) -> None:
        self.add("user", message={"role": "user", "content": content}, **fields)

    def assistant(self, mid: str, *blocks: dict, **fields: object) -> None:
        message = {"id": mid, "role": "assistant", "model": "claude-demo-1", "content": blocks}
        self.add("assistant", message=message, **fields)

    def result(self, tool_id: str, content: str, **fields: object) -> None:
        block = {"type": "tool_result", "tool_use_id": tool_id, "content": content}
        self.user([block], **fields)

    def rec(self, **fields: object) -> Agent:
        values = {"state": "working", "transcript_path": str(self.path), **fields}
        return Agent(key="claude-0123456789ab", host="box1", kind="claude", **values)

    def turns(self, **options: object) -> list:
        return list(HARNESS.transcript(self.rec(), **options).turns)


@pytest.fixture
def rows(tmp_path: Path) -> Rows:
    return Rows(tmp_path)


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def use(tool_id: str, name: str = "Bash", **inp: object) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": inp}


def test_roles_merging_and_tool_join(rows: Rows) -> None:
    rows.user("do it")
    rows.assistant("m1", {"type": "thinking", "thinking": "hm"})
    rows.assistant("m1", text("Running."))
    rows.assistant("m1", use("t1", command="ls"))
    rows.assistant("m1", use("t2", command="pwd"))
    rows.result("t2", "/srv")
    rows.result("t1", "a\nb")
    rows.assistant("m2", text("Done."))
    user, first, second = rows.turns()
    assert (user.role, user.text) == ("user", "do it")
    assert (first.role, first.text, first.thinking) == ("assistant", "Running.", "hm")
    assert [t.output.head for t in first.tools] == ["a\nb", "/srv"]
    assert second.text == "Done."
    assert first.id.startswith("c:") and first.meta["model"] == "claude-demo-1"


def test_rows_that_are_not_conversation(rows: Rows) -> None:
    rows.add("api-request", body="x")
    rows.add("ai-title", title="t")
    rows.add("something-new", value=1)
    rows.user("aside", isSidechain=True)
    rows.add("attachment", attachment={"type": "file"})
    rows.user("hello")
    assert [t.text for t in rows.turns()] == ["hello"]


@pytest.mark.parametrize(
    ("content", "extra", "role", "marker", "shown"),
    [
        ("[Request interrupted by user]", {}, "event", "interrupted", "[Request"),
        ("summary", {"isCompactSummary": True}, "event", "compact", "Conversation compacted"),
        (
            "<task-notification><status>completed</status><summary>built</summary>"
            "</task-notification>",
            {},
            "event",
            "background_done",
            "built",
        ),
        (
            "<command-name>/model</command-name><command-args>x</command-args>",
            {},
            "event",
            None,
            "/model x",
        ),
        ("<system-reminder>r</system-reminder>", {}, "event", None, "<system-reminder>"),
        ("from a peer", {"origin": {"kind": "peer"}}, "event", None, "from a peer"),
        ("typed", {"origin": {"kind": "peer"}, "promptSource": "typed"}, "user", None, "typed"),
    ],
)
def test_user_rows(rows: Rows, content: str, extra: dict, role: str, marker, shown: str) -> None:
    rows.user(content, **extra)
    [turn] = rows.turns()
    assert (turn.role, turn.marker) == (role, marker)
    assert turn.text.startswith(shown)


def test_queued_commands(rows: Rows) -> None:
    rows.assistant("m1", use("t1", command="ls"))
    rows.add("queue-operation", operation="enqueue", content="and this")
    assert [t.marker for t in rows.turns()][-1] == "queued"
    rows.add("attachment", attachment={"type": "queued_command", "prompt": "and this"})
    assert [(t.role, t.marker) for t in rows.turns()][1:] == [("user", None)]


def test_api_errors(rows: Rows) -> None:
    reset = {"rate_limit_info": {"resetsAt": 1_900_000_000}}
    rows.assistant(
        "e1", text("Limit"), isApiErrorMessage=True, apiError="rate_limit", apiErrorParams=reset
    )
    rows.assistant("e2", text("Oops"), isApiErrorMessage=True, apiError="server_error")
    limit, error = rows.turns()
    assert (limit.marker, limit.meta["reset_at"]) == ("limit", 1_900_000_000)
    assert error.marker == "api_error"


def test_subagent_link(rows: Rows) -> None:
    (rows.dir / "subagents").mkdir(parents=True)
    (rows.dir / "subagents" / "agent-a1.jsonl").write_text("")
    rows.assistant("m1", use("t1", "Task", description="Look"), use("t2", "Agent"))
    rows.result("t1", "ok", toolUseResult={"agentId": "a1"})
    rows.result("t2", "ok", toolUseResult={"agentId": "../x"})
    [turn] = rows.turns()
    assert turn.tools[0].subagent == {"ref": "box1/claude-sub-a1", "title": "Look"}
    assert turn.tools[1].subagent is None


def test_a_subagent_file(rows: Rows) -> None:
    (rows.dir / "subagents").mkdir(parents=True)
    path = rows.dir / "subagents" / "agent-a1.jsonl"
    rows.user("task", isSidechain=True)
    path.write_text(rows.path.read_text())
    page = HARNESS.transcript(rows.rec(transcript_path=str(path), state="working"))
    assert [t.text for t in page.turns] == ["task"]


def test_found_by_session_id(rows: Rows, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows.user("hello")
    project = tmp_path / "home" / "projects" / "demo"
    project.mkdir(parents=True)
    (project / rows.path.name).write_text(rows.path.read_text())
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "home"))
    rec = rows.rec(transcript_path=str(tmp_path / "gone.jsonl"), session_id=SESSION)
    page = HARNESS.transcript(rec)
    assert page.source == "transcript" and page.turns[0].text == "hello"


def test_no_source_and_no_pane() -> None:
    rec = Agent(key="claude-0123456789ab", host="box1", kind="claude")
    with pytest.raises(NotFound):
        HARNESS.transcript(rec)
    with pytest.raises(NotFound):
        HARNESS.transcript(rec, around="c:0:x")


def test_persisted_output_only_from_tool_results(rows: Rows, tmp_path: Path) -> None:
    (rows.dir / "tool-results").mkdir(parents=True)
    inside, outside = rows.dir / "tool-results" / "a.txt", tmp_path / "outside.txt"
    inside.write_text("whole output")
    outside.write_text("not this")
    note = "<persisted-output>\nOutput too large (2KB). Full output saved to: {}\n\n"
    note += "Preview (first 2KB):\nwhole\n</persisted-output>"
    rows.assistant("m1", use("t1", command="a"), use("t2", command="b"))
    rows.result("t1", note.format(inside))
    rows.result("t2", note.format(outside))
    [turn] = rows.turns()
    assert turn.tools[0].output.head == "whole" and turn.tools[0].output.bytes == 2048
    rec = rows.rec()
    assert HARNESS.tool_output(rec, f"{turn.id}/t1") == {
        "text": "whole output",
        "bytes": 12,
        "truncated": False,
    }
    assert HARNESS.tool_output(rec, f"{turn.id}/t2")["text"] == "whole"


def test_tool_output_cap_redaction_and_hidden(rows: Rows) -> None:
    secret = "sk-ant-" + "a" * 30
    rows.user(f"key {secret}")
    rows.assistant("m1", use("t1", command="cat log"), use("t2", "Read", file_path="/srv/.env"))
    rows.result("t1", secret + " " + "x" * 300_000)
    rows.result("t2", "PASSWORD=hunter2")
    user, turn = rows.turns()
    assert secret not in user.text
    assert turn.tools[1].output.head == HIDDEN
    out = HARNESS.tool_output(rows.rec(), f"{turn.id}/t1")
    assert out["truncated"] and secret not in out["text"] and len(out["text"]) <= 200_000
    assert HARNESS.tool_output(rows.rec(), f"{turn.id}/t2")["text"] == HIDDEN
    for ref in (f"{turn.id}/none", "junk", "c:999999:x/t1"):
        with pytest.raises(NotFound):
            HARNESS.tool_output(rows.rec(), ref)


def test_cursor_around_and_live_turns(rows: Rows) -> None:
    rows.user("one")
    rows.assistant("m1", text("two"))
    rows.user("three")
    page = HARNESS.transcript(rows.rec())
    assert HARNESS.transcript(rows.rec(), page.cursor).turns == ()
    around = HARNESS.transcript(rows.rec(), around=page.turns[1].id)
    assert page.turns[1].id in [t.id for t in around.turns]
    asking = rows.rec(state="needs_permission", permission=Permission("Bash: x"), state_since=TS)
    assert HARNESS.transcript(asking).turns[-1].marker == "permission_pending"
    older = HARNESS.transcript(asking, before=page.cursor.split("@")[0])
    assert all(t.marker != "permission_pending" for t in older.turns)
