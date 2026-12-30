import pytest

from agentctl_core import agents
from agentctl_core.model.types import (
    Limit,
    Option,
    Permission,
    Question,
    QuestionPart,
    Tool,
    ToolOutput,
    Turn,
    TurnPage,
)


def tool(name, kind, summary, path="", *, error=False, diff=None):
    given = {"file_path": path} if path else {}
    output = ToolOutput(is_error=error)
    return Tool(summary, name, kind, summary, given, output, diff)


TURNS = (
    Turn("u1", role="user", text="Fix the parser"),
    Turn(
        "a1",
        role="assistant",
        text="Looking.\nDone soon.",
        tools=(
            tool("Read", "read", "Read a.py", "/p/a.py"),
            tool("Read", "read", "Read b.py", "/p/b.py"),
            tool("Read", "read", "Read env", "/p/.env"),
            tool("Edit", "edit", "Edit a.py", "/p/a.py"),
            tool("Write", "edit", "Write c.py", "/p/c.py"),
            tool("Edit", "edit", "Edit failed", "/p/d.py", error=True),
            tool("apply_patch", "edit", "patch", diff="*** Update File: e.py\n+x"),
        ),
    ),
)


def test_brief_from_record_and_turns(env, monkeypatch):
    rec = env.start(prompt="Fix the parser")
    monkeypatch.setattr(env.harness, "transcript", lambda *a, **k: TurnPage(TURNS, "c"))
    found = agents.brief(rec)
    assert found.ref == f"box1/{rec.key}" and found.task == "Fix the parser"
    assert found.source == "transcript" and found.now == "patch"
    assert [t["summary"] for t in found.last_tools][:2] == ["patch", "Edit failed"]
    assert len(found.last_tools) == 5 and found.last_tools[1]["is_error"]
    assert [(f["path"], f["op"]) for f in found.files_touched] == [
        ("e.py", "edit"),
        ("/p/c.py", "write"),
        ("/p/a.py", "edit"),
        ("/p/b.py", "read"),
    ]


def test_brief_without_a_conversation(env):
    rec = env.start()
    env.ctx.store.set_fields(rec.key, {"last_output": "one\ntwo"}, source="cli")
    found = agents.brief(f"box1/{rec.key}")
    assert (found.source, found.now, found.blocked_on) == ("record", "two", None)


@pytest.mark.parametrize(
    ("state", "fields", "expected"),
    [
        ("needs_permission", {"permission": Permission("Run ls?", (Option(1, "Yes"),))}, "Run ls?"),
        (
            "waiting_input",
            {"question": Question("fake", (QuestionPart("q0", "Which?"),))},
            "Which?",
        ),
        ("limited", {"limit": Limit("out of tokens", 5.0)}, "out of tokens"),
        ("error", {"attention": "boom"}, "boom"),
        ("done", {"background": "1 shell"}, "1 shell"),
    ],
)
def test_blocked_on(env, state, fields, expected):
    rec = env.start()
    env.ctx.store.set_state(rec.key, state, source="hook", event="x", fields=fields)
    blocked = agents.brief(rec).blocked_on
    kinds = {"needs_permission": "permission", "waiting_input": "question", "limited": "limit"}
    kinds |= {"error": "error", "done": "background"}
    assert (blocked["type"], blocked["text"]) == (kinds[state], expected)
