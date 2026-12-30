from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentctl_core.harness.claude import HARNESS, hooks
from agentctl_core.model.types import (
    STORE_FIELDS,
    USER_FIELDS,
    Agent,
    Limit,
    Patch,
    Question,
)


def record(state: str = "working", **fields: object) -> Agent:
    return Agent(key="claude-0123456789ab", host="box1", kind="claude", state=state, **fields)


def on(event: str, payload: dict, rec: Agent | None = None) -> Patch | None:
    patch = HARNESS.on_hook(event, payload, rec or record())
    if patch is not None:
        assert not set(patch.fields) & set(USER_FIELDS + STORE_FIELDS)
        assert patch.event == event
    return patch


def test_session_start() -> None:
    payload = {"session_id": "s1", "transcript_path": "/tmp/t.jsonl", "cwd": "/srv/demo"}
    patch = on("SessionStart", payload)
    assert patch.state is None and not patch.reviving
    assert patch.fields == payload


def test_session_start_revives_a_dead_record() -> None:
    patch = on("SessionStart", {"session_id": "s1"}, record("dead"))
    assert (patch.state, patch.reviving, patch.fields) == (
        "idle",
        True,
        {"session_id": "s1", "ended": None},
    )


def test_a_late_startup_does_not_revive_a_killed_agent() -> None:
    patch = on("SessionStart", {"session_id": "s1", "source": "startup"}, record("dead"))
    assert (patch.state, patch.reviving) == (None, False)
    patch = on("SessionStart", {"session_id": "s1", "source": "resume"}, record("dead"))
    assert (patch.state, patch.reviving) == ("idle", True)


def test_prompt_submitted() -> None:
    patch = on("UserPromptSubmit", {"prompt": "p" * 900})
    assert patch.state == "working"
    assert patch.fields["last_prompt"] == "p" * 500
    assert patch.fields["last_user_at"].endswith("+00:00")


def test_prompt_missing_keeps_the_old_one() -> None:
    assert "last_prompt" not in on("UserPromptSubmit", {"session_id": "s1"}).fields


def test_ask_user_question() -> None:
    questions = [{"question": "Which\ncolour?", "options": [{"label": "red"}, {"label": "blue"}]}]
    payload = {"tool_name": "AskUserQuestion", "tool_input": {"questions": questions}}
    patch = on("PreToolUse", payload)
    assert patch.state == "waiting_input"
    assert patch.fields["attention"] == "Which colour? [red / blue]"
    [part] = patch.fields["question"].parts
    assert (part.key, part.text, part.custom, part.multi) == ("q0", "Which colour?", True, False)
    assert [(o.n, o.label) for o in part.options] == [(1, "red"), (2, "blue")]


@pytest.mark.parametrize("tool_input", [None, {}, {"questions": []}, {"questions": ["x"]}, "no"])
def test_ask_user_question_malformed(tool_input: object) -> None:
    patch = on("PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": tool_input})
    assert patch.fields["attention"] == "Agent asks a question"


def test_other_tools() -> None:
    patch = on("PreToolUse", {"tool_name": "Bash"})
    assert (patch.state, patch.skip_if_working, patch.fields) == ("working", True, {})


def test_question_answered() -> None:
    patch = on("PostToolUse", {"tool_name": "AskUserQuestion"})
    assert (patch.state, patch.skip_if_working) == ("working", False)
    assert on("PostToolUse", {"tool_name": "Bash"}) is None


def test_idle_reminders_are_ignored() -> None:
    assert on("Notification", {"notification_type": "idle_prompt", "message": "x"}) is None
    assert on("Notification", {"message": "Claude is Waiting for your input"}) is None


def test_permission_wording_while_a_question_is_open() -> None:
    rec = record("waiting_input", attention="Which?", question=Question(kind="claude", parts=()))
    message = {"message": "Claude needs your permission to use AskUserQuestion"}
    assert on("Notification", message, rec) is None
    assert on("Notification", {"message": "Claude needs your permission"}, rec) is None


def test_ask_notification() -> None:
    message = {"message": "Claude needs your permission to use AskUserQuestion"}
    patch = on("Notification", message)
    assert patch.state == "waiting_input"
    assert patch.fields["attention"] == "Agent asks a question"
    assert on("Notification", message, record("waiting_input", attention="Which?")) is None
    assert on("Notification", message, record("waiting_input")) is not None


def test_permission_notification() -> None:
    patch = on("Notification", {"message": "Claude needs your PERMISSION to use Bash"})
    assert patch.state == "needs_permission"
    assert patch.fields == {"attention": "Claude needs your PERMISSION to use Bash"}


def test_other_notification() -> None:
    patch = on("Notification", {"message": "m" * 900})
    assert (patch.state, patch.fields["attention"]) == ("waiting_input", "m" * 500)


def test_stop_with_message() -> None:
    patch = on("Stop", {"last_assistant_message": "o" * 900})
    assert (patch.state, patch.fields) == ("done", {"last_output": "o" * 800, "background": ""})


def rows(*items: dict) -> str:
    return "".join(json.dumps(item) + "\n" for item in items)


def assistant(content: object, **extra: object) -> dict:
    return {"type": "assistant", "message": {"role": "assistant", "content": content}, **extra}


def test_stop_reads_the_transcript_tail(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    filler = {"type": "user", "message": {"role": "user", "content": "f" * 1000}}
    decoy = assistant([{"type": "text", "text": "decoy"}])
    path.write_text(rows(decoy) + rows(*[filler] * 100) + rows(*[filler] * 100))
    assert path.stat().st_size > 200_000
    assert on("Stop", {"transcript_path": str(path)}).fields["last_output"] == ""
    with path.open("a") as handle:
        handle.write(
            rows(assistant([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]))
        )
        handle.write(rows(assistant([{"type": "tool_use", "name": "Bash"}])))
        handle.write(rows(assistant("side", isSidechain=True)))
        handle.write('[1]\n{"broken\n')
    assert on("Stop", {"transcript_path": str(path)}).fields["last_output"] == "a\nb"
    rec = record(transcript_path=str(path))
    assert on("Stop", {"session_id": "s"}, rec).fields["last_output"] == "a\nb"


@pytest.mark.parametrize("path", ["/nonexistent", "/dev/zero", "bad\x00path"])
def test_stop_with_an_unreadable_transcript(path: str) -> None:
    assert on("Stop", {"transcript_path": path}).fields["last_output"] == ""


def test_stop_does_not_block_on_a_pipe(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")
    assert hooks.last_assistant(str(tmp_path / "pipe")) == ""


@pytest.mark.parametrize(
    ("error", "shown"),
    [("rate_limit", "usage limit"), ("billing_error", "billing: usage credits exhausted")],
)
def test_limits(error: str, shown: str) -> None:
    patch = on("StopFailure", {"error": error})
    assert patch.state == "limited"
    assert patch.fields == {"attention": shown, "limit": Limit(text=shown)}


@pytest.mark.parametrize(
    "payload",
    [
        {"error": "authentication_failed"},
        {"error": "x", "error_details": "OAuth token"},
        {"error_details": "Invalid API key"},
    ],
)
def test_login_errors(payload: dict) -> None:
    patch = on("StopFailure", payload)
    assert (patch.state, patch.fields["error_kind"]) == ("error", "auth")


def test_other_errors() -> None:
    patch = on("StopFailure", {"error": "server_error"})
    assert patch.fields == {"attention": "server_error", "error_kind": None}
    assert on("StopFailure", {"error_details": {"message": "boom"}}).fields["attention"] == "boom"
    assert on("StopFailure", {"session_id": "s"}).fields["attention"] == "Agent failed"


def test_session_end() -> None:
    assert on("SessionEnd", {"reason": "exit"}) == Patch("SessionEnd", state="dead")
    assert on("SessionEnd", {"reason": "prompt_input_exit"}).state == "dead"  # /exit


@pytest.mark.parametrize("reason", ["clear", "resume"])
def test_a_session_replaced_by_another_is_not_the_end(reason: str) -> None:
    assert on("SessionEnd", {"reason": reason}) is None


def test_unknown_and_empty() -> None:
    assert on("PreCompact", {"session_id": "s"}) is None
    assert on("Stop", {}) is None
    assert HARNESS.on_hook("Stop", ["x"], None) is None


def test_lone_surrogates_are_replaced() -> None:
    patch = on("UserPromptSubmit", {"prompt": "a\ud800b"})
    patch.fields["last_prompt"].encode("utf-8")


def ask(*questions: dict) -> dict:
    return {"tool_name": "AskUserQuestion", "tool_input": {"questions": list(questions)}}


def part(text: str, *labels: str, **extra: object) -> dict:
    options = [{"label": label, "description": f"about {label}"} for label in labels]
    return {"question": text, "header": text.rsplit(maxsplit=1)[-1], "options": options, **extra}


BASH = {"tool_name": "Bash", "tool_input": {"command": "touch a\n&& ls", "description": "Make a"}}


def test_full_question_parts() -> None:
    payload = ask(
        part("Which colour?", "Red", "Blue"), part("Which fruits?", "Apple", multiSelect=True)
    )
    patch = on("PreToolUse", payload)
    colour, fruits = patch.fields["question"].parts
    assert (colour.title, colour.options[0].description) == ("colour?", "about Red")
    assert (fruits.key, fruits.multi) == ("q1", True)
    assert patch.fields["attention"] == "Which colour? [Red / Blue]"


def test_question_limits() -> None:
    labels = [f"{n} " + "x" * 300 for n in range(20)]
    patch = on("PreToolUse", ask(*[part("Pick several", *labels, multiSelect=True)] * 6))
    parts = patch.fields["question"].parts
    assert len(parts) == 4 and len(parts[0].options) == 12
    assert len(parts[0].options[0].label) == 200
    assert len(patch.fields["attention"]) == 200
    assert patch.fields["attention"].startswith("Pick several (choose several) [")


def test_the_permission_request_of_the_question_is_ignored() -> None:
    assert on("PermissionRequest", ask(part("Which colour?", "Red"))) is None


def test_permission_request() -> None:
    patch = on("PermissionRequest", BASH)
    assert patch.state == "needs_permission"
    assert patch.fields["attention"] == "Bash: touch a && ls"
    permission = patch.fields["permission"]
    assert permission.text == "Bash: touch a\n&& ls"
    assert permission.options == ()
    assert permission.id == hooks.call_hash("Bash", BASH["tool_input"])
    assert len(permission.id) == 12


@pytest.mark.parametrize(
    ("tool_input", "shown"),
    [({"file_path": "/srv/a"}, "Edit: /srv/a"), ({"description": "d"}, "Edit: d"), ({}, "Edit")],
)
def test_permission_text(tool_input: dict, shown: str) -> None:
    patch = on("PermissionRequest", {"tool_name": "Edit", "tool_input": tool_input})
    assert patch.fields["attention"] == shown


def test_a_late_tool_start_does_not_hide_its_own_prompt() -> None:
    assert on("PreToolUse", BASH).state == "working"
    asked = on("PermissionRequest", BASH)
    rec = record("needs_permission", permission=asked.fields["permission"])
    assert on("PreToolUse", BASH, rec) is None
    other = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    assert on("PreToolUse", other, rec).state == "working"


def test_notifications_over_an_open_prompt() -> None:
    rec = record("needs_permission")
    assert on("Notification", {"message": "Claude needs your permission"}, rec) is None
    assert on("Notification", {"message": "anything else"}, rec) is None
    asked = on("PreToolUse", ask(part("Which colour?", "Red")))
    open_ = record("waiting_input", question=asked.fields["question"])
    prompt = {"message": "Attention", "notification_type": "permission_prompt"}
    assert on("Notification", prompt, open_) is None


@pytest.mark.parametrize(
    ("tasks", "shown"),
    [
        ([], ""),
        (None, ""),
        (["a", "b"], "2 tasks"),
        ([{"type": "shell"}, {"kind": "monitor"}], "1 shell · 1 monitor"),
        ([{"type": "shell"}, {"type": "shell"}, {}], "2 shells · 1 task"),
    ],
)
def test_background_after_stop(tasks: object, shown: str) -> None:
    patch = on("Stop", {"last_assistant_message": "x", "background_tasks": tasks})
    assert patch.fields["background"] == shown


def test_subagent_stop_changes_nothing() -> None:
    assert on("SubagentStop", {"agent_type": "", "session_id": "s"}, record("done")) is None


@pytest.mark.parametrize(
    ("model", "captured"),
    [("claude-demo-1", True), ("<synthetic>", False), ("", False), (3, False)],
)
def test_model_is_captured(model: object, captured: bool) -> None:
    patch = on("UserPromptSubmit", {"prompt": "go", "model": model})
    assert ("model" in patch.fields) is captured
