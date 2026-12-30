"""Events shaped as opencode 2.5.1 sends them, with invented ids."""

from __future__ import annotations

from dataclasses import replace

import pytest

from agentctl_core.harness.opencode import HARNESS
from agentctl_core.model.types import Agent, Option, Patch

SID, OTHER = "ses_0000demo", "ses_0000child"
REC = Agent(key="opencode-0123456789ab", host="box1", kind="opencode", session_id=SID)


def hook(event: str, rec: Agent = REC, **data) -> Patch | None:
    return HARNESS.on_hook(event, {"sessionID": SID, **data}, rec)


def test_created_root_and_child() -> None:
    model = {"providerID": "provider", "id": "model"}
    patch = HARNESS.on_hook("session.created", {"sessionID": OTHER, "model": model}, REC)
    assert patch.state is None and not patch.reviving
    assert patch.fields == {"session_id": OTHER, "model": "provider/model"}
    child = {"sessionID": OTHER, "parentID": SID}
    assert HARNESS.on_hook("session.created", child, REC) is None


def test_a_turn() -> None:
    item = {"type": "user", "payload": {"text": "Say hello."}}
    patch = hook("session.inbox.enqueued", item=item)
    assert patch.state == "working" and patch.fields["last_prompt"] == "Say hello."
    assert patch.fields["last_user_at"]
    assert hook("session.inbox.enqueued", item={"type": "synthetic"}) is None
    started = hook("session.execution.started")
    assert started.state == "working" and started.skip_if_working
    done = hook("session.execution.succeeded", last_output="Hello!", background="1 shell")
    assert done.state == "done"
    assert done.fields == {"last_output": "Hello!", "background": "1 shell"}
    assert hook("session.execution.interrupted").state == "idle"


def test_any_event_that_names_the_model_corrects_the_record() -> None:
    model = {"providerID": "provider", "id": "chosen-by-the-tui"}
    started = hook("session.execution.started", model=model)
    assert started.fields["model"] == "provider/chosen-by-the-tui"
    assert "model" not in hook("session.execution.started").fields


@pytest.mark.parametrize(
    ("error", "state", "kind"),
    [
        ({"type": "provider", "message": "Model unavailable"}, "error", None),
        ({"message": "401 Unauthorized"}, "error", "auth"),
        ({"message": "Rate limit reached, try again in 2 hours"}, "limited", None),
        ({"message": "Rate limit exceeded"}, "limited", None),
        ({"message": "You exceeded your current quota"}, "limited", None),
    ],
)
def test_failed(error: dict, state: str, kind: str | None) -> None:
    patch = hook("session.execution.failed", error=error)
    assert patch.state == state
    assert patch.fields["attention"] == error["message"]
    assert patch.fields.get("error_kind") == kind
    if "2 hours" in error["message"]:
        assert patch.fields["limit"].reset_at


def test_permission() -> None:
    patch = hook("permission.asked", id="per_1", action="shell", resources=["touch x", "y"])
    assert patch.state == "needs_permission"
    assert patch.fields["attention"] == "shell: touch x y"
    permission = patch.fields["permission"]
    assert permission.id == "per_1"
    assert [o.value for o in permission.options] == ["once", "always", "reject"]
    assert hook("permission.replied", requestID="per_1", reply="once").state == "working"


def test_form() -> None:
    red = {"value": "r", "label": "Red", "description": "warm"}
    fields = [
        {"key": "q0", "title": "Colour", "description": "Which colour?", "type": "string"}
        | {"options": [red], "custom": True},
        {"key": "q1", "title": "Fruits", "type": "multiselect", "options": [red]},
        {"key": "q2", "title": "Count", "type": "number", "required": False},
    ]
    form = {"id": "frm_1", "sessionID": SID, "title": "Questions", "fields": fields}
    patch = HARNESS.on_hook("form.created", {"form": form}, REC)
    assert patch.state == "waiting_input" and patch.fields["attention"] == "Which colour?"
    question = patch.fields["question"]
    assert (question.kind, question.id, question.title) == ("form", "frm_1", "Questions")
    first, second, third = question.parts
    assert first.options == (Option(1, "Red", "r", "warm"),) and first.custom and not first.multi
    assert second.multi and second.text == "Fruits"
    assert third.kind == "number" and not third.required
    assert hook("form.replied").state == "working"
    assert hook("form.cancelled").state == "working"


def test_other_sessions_and_background() -> None:
    other = {"sessionID": OTHER}
    assert HARNESS.on_hook("session.execution.succeeded", other, REC) is None
    foreign = {"form": {"id": "frm_1", "sessionID": OTHER, "fields": []}}
    assert HARNESS.on_hook("form.created", foreign, REC) is None
    assert hook("actl.background", background="1 shell") is None
    patch = hook("actl.background", replace(REC, state="done"), background="1 shell")
    assert patch.state is None and patch.fields == {"background": "1 shell"}
    assert hook("session.text.delta") is None


def test_a_subagents_prompts_show_on_the_parent() -> None:
    asked = {"sessionID": OTHER, "id": "per_9", "action": "shell", "resources": ["rm x"]}
    patch = HARNESS.on_hook("permission.asked", {**asked, "child": True}, REC)
    assert patch.state == "needs_permission"
    assert patch.fields["attention"] == "subagent: shell: rm x"
    permission = patch.fields["permission"]
    assert permission.text == "subagent: shell: rm x" and permission.id == f"{OTHER}/per_9"
    assert len(permission.options) == 3
    waiting = replace(REC, state="needs_permission", permission=permission)
    replied = {"sessionID": OTHER, "requestID": "per_9", "child": True}
    assert HARNESS.on_hook("permission.replied", replied, waiting).state == "working"
    assert HARNESS.on_hook("permission.replied", replied, REC) is None  # not what it asks
    form = {"id": "frm_9", "sessionID": OTHER, "title": "Pick", "fields": []}
    patch = HARNESS.on_hook("form.created", {"form": form, "child": True}, REC)
    assert patch.state == "waiting_input" and patch.fields["question"].id == f"{OTHER}/frm_9"
    assert patch.fields["attention"] == "subagent: Pick"
    waiting = replace(REC, state="waiting_input", question=patch.fields["question"])
    cancelled = {"form": {"id": "frm_9", "sessionID": OTHER}, "child": True}
    assert HARNESS.on_hook("form.cancelled", cancelled, waiting).state == "working"
    # every other event of a child stays away from the parent, marked or not
    for event in ("session.execution.started", "session.execution.succeeded"):
        assert HARNESS.on_hook(event, {"sessionID": OTHER, "child": True}, REC) is None
