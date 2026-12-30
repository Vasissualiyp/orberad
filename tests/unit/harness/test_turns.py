"""Tool summaries, diffs, caps, redaction, the live turn and the screen page."""

from __future__ import annotations

import json

import pytest

from agentctl_core.harness import tools, turns
from agentctl_core.kernel.errors import NotFound, TmuxError
from agentctl_core.model.types import (
    Agent,
    Limit,
    Option,
    PaneText,
    Permission,
    Question,
    QuestionPart,
    TmuxLoc,
)
from agentctl_core.tmux import server as tmux

REC = Agent(
    key="claude-0123456789ab", host="box1", kind="claude", tmux=TmuxLoc("/tmp/x.sock", pane_id="%3")
)
SECRET = "sk-ant-" + "a" * 30
PATCH = "*** Begin Patch\n*** Update File: src/a.py\n@@\n-old\n+new\n+more\n*** End Patch"


@pytest.mark.parametrize(
    ("name", "inp", "raw", "summary"),
    [
        ("Bash", {"command": "pytest -q\nls"}, None, "$ pytest -q"),
        ("shell", {"command": ["bash", "-lc", "ls -l"]}, None, "$ ls -l"),
        ("exec", {}, 'await tools.exec_command({cmd: "make test"})', "$ make test"),
        ("Read", {"file_path": "a.py", "offset": 5, "limit": 10}, None, "Read a.py:5-14"),
        ("Read", {"file_path": "a.py", "offset": 5}, None, "Read a.py:5-"),
        ("Edit", {"file_path": "a", "old_string": "x", "new_string": "y"}, None, "Edit a (+1 −1)"),
        ("Write", {"file_path": "a", "content": "1\n2"}, None, "Write a (+2 −0)"),
        ("Grep", {"pattern": "foo", "path": "src"}, None, 'Grep "foo" in src'),
        ("Glob", {"pattern": "*.py"}, None, 'Glob "*.py"'),
        ("list", {}, None, "List ."),
        (
            "TodoWrite",
            {"todos": [{"status": "completed"}, {"status": "in_progress", "content": "go"}]},
            None,
            "Todos 1/2 done · go",
        ),
        ("Task", {"description": "look"}, None, "Subagent: look"),
        ("Agent", {"prompt": "find it\nnow"}, None, "Subagent: find it"),
        ("WebFetch", {"url": "https://example.com/x"}, None, "example.com"),
        ("WebSearch", {"query": "q"}, None, 'Search "q"'),
        ("mcp__a__b", {}, None, "a.b"),
        ("apply_patch", {}, PATCH, "apply_patch src/a.py (+2 −1)"),
        ("Skill", {"name": "s"}, None, "Skill s"),
        ("Other", {}, None, "Other"),
        # opencode's names and inputs
        ("shell", {"command": "pytest -q", "workdir": "/home/alice"}, None, "$ pytest -q"),
        (
            "edit",
            {"path": "a.py", "oldString": "x", "newString": "y\nz"},
            None,
            "Edit a.py (+2 −1)",
        ),
        ("write", {"path": "a.py", "content": "1\n2\n3"}, None, "Write a.py (+3 −0)"),
        ("read", {"path": "a.py", "offset": 3, "limit": 2}, None, "Read a.py:3-4"),
        ("grep", {"path": "src", "pattern": "foo"}, None, 'Grep "foo" in src'),
        ("webfetch", {"url": "https://example.com/a", "format": "text"}, None, "example.com"),
        (
            "question",
            {"questions": [{"question": "Which colour?"}]},
            None,
            "Question: Which colour?",
        ),
        ("execute", {"code": "print(1)\nprint(2)"}, None, "Code: print(1)"),
        # the question tools of all three, alike
        (
            "AskUserQuestion",
            {"questions": [{"question": "Which colour?", "header": "Colour"}, {"question": "B?"}]},
            None,
            "Question: Which colour? +1",
        ),
        (
            "request_user_input_async",
            {"questions": [{"title": "Go on?"}]},
            None,
            "Question: Go on?",
        ),
        ("question", {"questions": "not a list"}, None, "Question"),
    ],
)
def test_summary(name: str, inp: dict, raw: str | None, summary: str) -> None:
    assert tools.tool_summary(name, inp, raw) == summary


def test_kinds() -> None:
    names = ["Bash", "Edit", "write", "Read", "Grep", "WebFetch", "Task", "mcp__a__b", "todowrite"]
    kinds = ["bash", "edit", "edit", "read", "search", "web", "agent", "mcp", "other"]
    assert [tools.tool_kind(n) for n in names] == kinds
    opencode = ["shell", "edit", "write", "read", "grep", "webfetch", "question", "execute"]
    assert [tools.tool_kind(n) for n in opencode] == [
        *("bash", "edit", "edit", "read", "search", "web", "other", "bash")
    ]
    diff, added, removed = tools.edit_diff(
        "edit", {"path": "a", "oldString": "x", "newString": "y"}
    )
    assert (added, removed) == (1, 1) and diff.startswith("--- a/a\n+++ b/a")


def test_diffs() -> None:
    edits = {"file_path": "a", "edits": [{"old_string": "1", "new_string": "2"}] * 2}
    diff, added, removed = tools.edit_diff("MultiEdit", edits)
    assert (added, removed) == (2, 2) and diff.startswith("--- a/a\n+++ b/a\n@@")
    diff, added, _ = tools.edit_diff("Write", {"file_path": "n", "content": "x\n" * 500})
    assert added == 500 and len(diff.splitlines()) == tools.CAP_DIFF_LINES + 1
    assert tools.edit_diff("apply_patch", {"input": PATCH})[1:] == (2, 1)
    assert tools.edit_diff("Bash", {"command": "ls"}) == (None, 0, 0)


def test_small_helpers() -> None:
    assert turns.iso("2026-01-02T03:04:05Z").startswith("2026-01-02T03:04:05")
    assert turns.iso(1_700_000_000_000) == turns.iso("1700000000") != ""
    assert turns.iso(None) == turns.iso("soon") == ""
    blocks = [{"type": "text", "text": "a"}, {"type": "image"}, {"type": "tool_use"}]
    assert turns.blocks_text(blocks) == "a\n[image]"
    assert tools.codex_command("x") == ""
    assert [turns.clamp(v) for v in (0, 7, 999, "x", None)] == [1, 7, 200, 40, 40]
    assert tools.tool("i", "Monitor", {}).background
    assert tools.tool("i", "Bash", {"run_in_background": True}).background


def done(name: str, inp: dict, output: str = "", raw: str | None = None) -> turns.Draft:
    tool = tools.tool("t1", name, inp, raw)
    tool.text = output
    return turns.Draft("c:0:ab", "", "assistant", tools=[tool])


def test_caps() -> None:
    draft = turns.Draft("c:0:ab", "", "assistant", text="a" * 9000, thinking="b" * 900)
    draft.meta = {"model": "m", "cursor_start": "b0", "cursor_end": "b1@x"}
    turn = turns.finish(draft, 3)
    assert (len(turn.text), turn.text_truncated, len(turn.thinking), turn.seq) == (
        8000,
        True,
        400,
        3,
    )
    assert turn.meta == {"model": "m"}


def test_input_and_output_are_bounded() -> None:
    output = "\n".join(f"l{i}" for i in range(100))
    tool = turns.finish(done("Other", {f"k{i}": "v" * 900 for i in range(9)}, output), 1).tools[0]
    assert len(json.dumps(tool.input).encode()) <= turns.CAP_INPUT
    out = tool.output
    assert (out.head.split("\n")[-1], out.tail.split("\n")[0]) == ("l19", "l95")
    assert (out.lines, out.bytes, out.full_ref) == (100, len(output), "c:0:ab/t1")
    long = turns.finish(done("Other", {}, "x" * 5000), 1).tools[0].output
    assert len(long.head) == 601 and long.tail == ""
    running = turns.Draft("i", "", "assistant", tools=[tools.tool("t", "Bash", {})])
    assert turns.finish(running, 1).tools[0].output is None


def test_everything_is_redacted() -> None:
    edit = {"file_path": "a", "old_string": "x", "new_string": SECRET}
    draft = done("Edit", edit, f"out {SECRET}")
    draft.text = draft.thinking = f"say {SECRET}"
    draft.tools.append(tools.tool("t2", "Bash", {"command": "x" * 150 + " " + SECRET}))
    draft.tools.append(tools.tool("t3", "exec", {}, f'tools.exec_command({{cmd:"{SECRET}"}})'))
    draft.tools[0].subagent = {"ref": "box1/x", "title": SECRET}
    shown = repr(turns.finish(draft, 1))
    assert "sk-ant-aaaa" not in shown and "redacted" in shown


def test_key_block_does_not_leak_into_the_tail() -> None:
    # the marker lines are put together here, as in the kernel's tests, so that no file holds one
    begin, end = (f"-----{edge} PRIVATE" + " KEY-----" for edge in ("BEGIN", "END"))
    block = begin + "\n" + "QUJD\n" * 40 + end
    assert "QUJD" not in repr(turns.finish(done("Other", {}, block), 1))


@pytest.mark.parametrize(
    ("name", "inp"),
    [
        ("Read", {"file_path": "/home/alice/src/demo-project/.env"}),
        ("Read", {"file_path": "id_ed25519"}),
        ("Write", {"file_path": "/home/alice/.ssh/config", "content": "Host topsecretvalue"}),
        ("Bash", {"command": "cat .env"}),
        ("Bash", {"command": "bash -lc 'head -1 keys/server.pem'"}),
        ("Bash", {"command": "printenv"}),
        ("apply_patch", {"input": PATCH.replace("src/a.py", ".env")}),
    ],
)
def test_hidden(name: str, inp: dict) -> None:
    tool = turns.finish(done(name, inp, "PLAINVALUE topsecretvalue"), 1).tools[0]
    assert tool.diff is None and tool.output.head == "‹file contents hidden›"
    assert "PLAINVALUE" not in repr(tool) and "topsecretvalue" not in repr(tool.input)


def test_not_hidden() -> None:
    tool = turns.finish(done("Bash", {"command": "ls -l src"}, "a.py"), 1).tools[0]
    assert tool.output.head == "a.py"


def test_open_turn() -> None:
    a, u, e = (turns.Draft(r, "", r) for r in ("assistant", "user", "event"))
    assert turns.open_turn([u, a, e]) is a
    assert turns.open_turn([a, u]) is None and turns.open_turn([]) is None


def respond(rec: Agent, *drafts: turns.Draft, before: str | None = None):
    raw = turns.RawPage(list(drafts), "c", "f")
    return turns.respond(rec, raw, since=None, before=before)


def test_live_turns() -> None:
    at = "2026-01-02T03:04:05+00:00"
    options = (Option(1, "Yes"), Option(2, "No"))
    asked = Agent(
        key=REC.key,
        host="box1",
        kind="claude",
        state="needs_permission",
        state_since=at,
        permission=Permission(f"Bash: {SECRET}", options),
    )
    [turn] = respond(asked).turns
    assert (turn.id, turn.marker, turn.expect_since) == (f"p:{at}", "permission_pending", at)
    assert turn.options == options and SECRET not in turn.text and turn.seq == 1
    assert respond(asked, before="b9").turns == ()

    question = Question("claude", (QuestionPart("q0", "Which?", options=options),))
    waiting = Agent(
        key=REC.key,
        host="box1",
        kind="claude",
        state="waiting_input",
        state_since=at,
        attention="Which?",
        question=question,
    )
    [turn] = respond(waiting).turns
    assert (turn.id, turn.marker, turn.text, turn.options) == (
        f"w:{at}",
        "waiting_input",
        "Which?",
        options,
    )

    limited = Agent(
        key=REC.key,
        host="box1",
        kind="claude",
        state="limited",
        state_since=at,
        limit=Limit("Limit reached", 5.0),
    )
    [turn] = respond(limited).turns
    assert (turn.marker, turn.text, turn.meta) == ("limit", "Limit reached", {"reset_at": 5.0})
    shown = respond(limited, turns.Draft("c:0:a", "", "event", marker="limit"))
    assert len(shown.turns) == 1
    assert respond(REC).turns == ()


class Screen:
    text = "> hi\nhello there"
    error: Exception | None = None

    def capture(self, pane_id: str, *, lines: int = 200, ansi: bool = False) -> PaneText:
        assert (pane_id, lines, ansi) == ("%3", 200, False)
        if self.error:
            raise self.error
        return PaneText(self.text)


@pytest.fixture
def screen(monkeypatch: pytest.MonkeyPatch) -> Screen:
    fake = Screen()
    monkeypatch.setattr(tmux, "server_for", lambda rec: fake)
    return fake


def test_screen_page(screen: Screen) -> None:
    page = turns.screen_page(REC)
    [turn] = page.turns
    assert (turn.id, turn.role, turn.marker, turn.text) == (
        "screen",
        "event",
        "screen",
        screen.text,
    )
    assert page.source == "screen" and (page.kind, page.key) == ("claude", REC.key)
    assert page.cursor.startswith("s") and len(page.cursor) == 13
    assert turns.screen_page(REC, page.cursor).turns == ()
    screen.text += "\nmore"
    assert turns.screen_page(REC, page.cursor).turns
    assert turns.screen_page(REC, before="x").turns == ()


def test_screen_redacted_capped_and_unreadable(screen: Screen) -> None:
    screen.text = "old " * 3000 + f"\nkey {SECRET}"
    [turn] = turns.screen_page(REC).turns
    assert SECRET not in turn.text and len(turn.text) == 8000 and turn.text_truncated
    screen.error = TmuxError("no such pane")
    with pytest.raises(NotFound):
        turns.screen_page(REC)
    with pytest.raises(NotFound):
        turns.screen_page(Agent(key=REC.key, host="box1", kind="claude"))
