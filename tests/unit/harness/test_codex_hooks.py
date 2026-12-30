"""Codex hook payloads, synthetic but of the shapes the real program sends."""

from __future__ import annotations

from typing import Any

from agentctl_core.harness.codex import HARNESS
from agentctl_core.model.types import STORE_FIELDS, USER_FIELDS, Agent, Patch

SESSION = "11111111-2222-4333-8444-555555555555"
COMMON = {
    "session_id": SESSION,
    "turn_id": "turn-1",
    "transcript_path": "/home/alice/rollout.jsonl",
    "cwd": "/home/alice/src/demo-project",
    "model": "model-a",
    "permission_mode": "default",
}
ASK = {
    "tool_name": "request_user_input_async",
    "tool_input": {
        "questions": [
            {"title": "Which colour?", "options": ["Red", "Blue"]},
            {"title": "Which fruit?", "options": ["Apple", "Pear"]},
        ]
    },
}


def record(state: str = "working", **fields: Any) -> Agent:
    return Agent(key="codex-0123456789ab", host="box1", kind="codex", state=state, **fields)


def on(event: str, extra: dict, rec: Agent | None = None) -> Patch | None:
    payload = {**COMMON, "hook_event_name": event, **extra}
    patch = HARNESS.on_hook(event, payload, rec or record())
    if patch is not None:
        assert not set(patch.fields) & set(USER_FIELDS + STORE_FIELDS)
        assert patch.event == event and patch.fields["model"] == "model-a"
    return patch


def after(rec: Agent, patch: Patch) -> Agent:
    fields = {k: v for k, v in patch.fields.items() if k != "model"}
    return record(patch.state or rec.state, **fields)


def test_session_start_and_revival() -> None:
    patch = on("SessionStart", {"source": "startup"}, record("dead"))
    assert patch.state is None and not patch.reviving
    assert patch.fields["session_id"] == SESSION
    assert patch.fields["transcript_path"] == COMMON["transcript_path"]
    revived = on("SessionStart", {"source": "resume"}, record("dead"))
    assert revived.state == "idle" and revived.reviving


def test_prompt_and_stop() -> None:
    patch = on("UserPromptSubmit", {"prompt": "Say hello."})
    assert patch.state == "working" and patch.fields["last_prompt"] == "Say hello."
    patch = on("Stop", {"last_assistant_message": "Hello " * 400})
    assert patch.state == "done" and len(patch.fields["last_output"]) == 800


def test_a_question_waits_through_its_own_stop() -> None:
    asked = on("PreToolUse", ASK)
    assert asked.state == "waiting_input"
    question = asked.fields["question"]
    assert question.kind == "codex" and [p.key for p in question.parts] == ["q0", "q1"]
    assert [(o.n, o.label) for o in question.parts[0].options] == [(1, "Red"), (2, "Blue")]
    assert asked.fields["attention"] == "Which colour? [Red / Blue]"
    waiting = after(record(), asked)
    assert on("PostToolUse", {**ASK, "tool_response": "{}"}, waiting) is None
    assert on("Stop", {"last_assistant_message": None}, waiting) is None
    answered = on("UserPromptSubmit", {"prompt": "Red and Pear"}, waiting)
    assert answered.state == "working"


def test_permission_request() -> None:
    command = {"command": "touch probe"}
    before = on("PreToolUse", {"tool_name": "Bash", "tool_input": command})
    assert before.state == "working" and before.skip_if_working
    full = {**command, "description": "May I create the file?"}
    patch = on("PermissionRequest", {"tool_name": "Bash", "tool_input": full})
    assert patch.state == "needs_permission"
    assert patch.fields["attention"] == "Bash: May I create the file?"
    permission = patch.fields["permission"]
    assert permission.text == "Bash: touch probe" and permission.options == ()
    asking = after(record(), patch)
    # the late report of the same call, which has no description
    assert on("PreToolUse", {"tool_name": "Bash", "tool_input": command}, asking) is None
    other = {"tool_name": "Bash", "tool_input": {"command": "true"}}
    assert on("PreToolUse", other, asking).state == "working"


def test_interrupt_and_end() -> None:
    assert on("Interrupt", {}).state == "idle"
    assert on("SessionEnd", {"reason": "exit"}).state == "dead"
    assert on("SessionEnd", {"reason": "clear"}) is None
    assert on("SessionEnd", {"reason": "resume"}) is None
