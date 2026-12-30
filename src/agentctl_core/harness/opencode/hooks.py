"""What one event reported by our opencode plugin means for the agent's record.

Pure. Nothing here may raise: a payload that makes no sense gives None.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from agentctl_core.harness import prompts
from agentctl_core.kernel import clock, text
from agentctl_core.model import types as model
from agentctl_core.model.types import Agent, Patch

ID_CAP, ATTENTION_CAP, PROMPT_CAP, OUTPUT_CAP = 200, 500, 500, 800
CHILD_EVENTS = ("permission.asked", "permission.replied", "form.created", "form.replied")
CHILD_EVENTS += ("form.cancelled",)
SUBAGENT = "subagent: "
PERMISSION_OPTIONS = (
    model.Option(1, "Allow once", "once"),
    model.Option(2, "Allow always", "always"),
    model.Option(3, "Reject", "reject"),
)


def _str(data: Any, name: str, limit: int = ID_CAP) -> str:
    value = data.get(name) if isinstance(data, Mapping) else None
    return prompts.clean(value, limit) if isinstance(value, str) else ""


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def session_of(payload: Mapping[str, Any]) -> str:
    form = payload.get("form")
    return _str(payload, "sessionID") or _str(form, "sessionID")


def map_event(event: str, payload: Mapping[str, Any], rec: Agent | None = None) -> Patch | None:
    try:
        handler = _HANDLERS.get(event)
        if handler is None or not isinstance(payload, Mapping) or not payload:
            return None
        if payload.get("child") is True:  # a subagent's prompt, reported on its parent
            return _child(event, payload, rec) if event in CHILD_EVENTS else None
        if event != "session.created":
            session = session_of(payload)
            if session and rec is not None and rec.session_id and session != rec.session_id:
                return None  # another session of the same server: a child, or one left behind
        found = handler(event, payload, rec)
        # whichever event names the model corrects the record (a switch may not have held)
        if found is not None and (model := _model(payload)) and "model" not in found.fields:
            found = replace(found, fields={**found.fields, "model": model})
        return found
    except Exception:  # a hook must never fail because of what the harness sent
        return None


def _model(payload: Mapping[str, Any]) -> str:
    model = payload.get("model")
    if _str(model, "providerID") and _str(model, "id"):
        return f"{_str(model, 'providerID')}/{_str(model, 'id')}"
    return ""


def _created(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    if payload.get("parentID"):
        return None
    fields = {}
    if _str(payload, "sessionID"):
        fields["session_id"] = _str(payload, "sessionID")
    if model := _model(payload):
        fields["model"] = model
    return Patch(event, fields=fields)


def _enqueued(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    item = payload.get("item")
    if not isinstance(item, Mapping) or item.get("type") != "user":
        return None
    fields = {"last_user_at": clock.iso()}
    prompt = _str(item.get("payload"), "text", PROMPT_CAP)
    if prompt:
        fields["last_prompt"] = prompt
    return Patch(event, state="working", fields=fields)


def _succeeded(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    fields = {
        "last_output": _str(payload, "last_output", OUTPUT_CAP),
        "background": _str(payload, "background"),
    }
    return Patch(event, state="done", fields=fields)


def _failed(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    from agentctl_core.harness import screen

    error = prompts.clean(text.plain(payload.get("error")), ATTENTION_CAP) or "Agent failed"
    if re.search(screen.LIMITED["opencode"], error, re.I):
        limit = model.Limit(text=error, reset_at=screen.reset_hint(error, time.time()))
        return Patch(event, state="limited", fields={"attention": error, "limit": limit})
    auth = screen.auth_error("opencode", error)
    fields = {"attention": error, "error_kind": "auth" if auth else None}
    return Patch(event, state="error", fields=fields)


# what the plugin reports beside the request itself: names, not what is approved
ENVELOPE = frozenset({"id", "sessionID", "action", "source", "child", "background", "last_output"})


def _approval(payload: Mapping[str, Any], prompt: str) -> dict[str, Any]:
    """The request is the tool input here; without its resources it is not known (a report that
    was too long loses them)."""
    resources = payload.get("resources")
    if not isinstance(resources, list):
        return {}
    values = {k: v for k, v in payload.items() if k not in ENVELOPE}
    if len(resources) == 1 and isinstance(resources[0], str):  # more: where each one ends counts
        values["resources"] = resources[0]
    return prompts.approval(payload.get("action") or "permission", values, prompt, "resources")


def _asked(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    resources = " ".join(r for r in _list(payload.get("resources")) if isinstance(r, str))
    prompt = prompts.clean(f"{_str(payload, 'action') or 'permission'}: {resources}", ATTENTION_CAP)
    permission = model.Permission(
        text=prompt,
        options=PERMISSION_OPTIONS,
        id=_str(payload, "id"),
        **_approval(payload, prompt),
    )
    fields = {"attention": prompt, "permission": permission}
    return Patch(event, state="needs_permission", fields=fields)


def _part(field: Mapping[str, Any]) -> model.QuestionPart:
    options = tuple(
        model.Option(
            number,
            _str(o, "label") or _str(o, "value"),
            _str(o, "value") or _str(o, "label"),
            _str(o, "description", ATTENTION_CAP),
        )
        for number, o in enumerate(_list(field.get("options")), 1)
        if isinstance(o, Mapping)
    )
    kind = "choice" if options else ("number" if field.get("type") == "number" else "text")
    title = _str(field, "title")
    return model.QuestionPart(
        key=_str(field, "key"),
        title=title,
        text=_str(field, "description", ATTENTION_CAP) or title,
        kind=kind,
        options=options,
        multi=field.get("type") == "multiselect",
        custom=bool(field.get("custom")),
        required=field.get("required") is not False,
    )


def _form(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    form = payload.get("form")
    if not isinstance(form, Mapping):
        return None
    parts = tuple(_part(f) for f in _list(form.get("fields")) if isinstance(f, Mapping))
    title = _str(form, "title")
    question = model.Question(kind="form", id=_str(form, "id"), title=title, parts=parts)
    attention = (parts[0].text if parts else "") or title or "Agent asks a question"
    fields = {"attention": attention, "question": question}
    return Patch(event, state="waiting_input", fields=fields)


def _child(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    """A child's permission or form: the request id keeps the child's session, `<session>/<id>`,
    as the answer goes there. Its reply moves the parent on only when that is what it asks."""
    session = session_of(payload)
    if not session:
        return None
    if event in ("permission.asked", "form.created"):
        patch = _HANDLERS[event](event, payload, rec)
        if patch is None:
            return None
        fields = dict(
            patch.fields, attention=prompts.clean(SUBAGENT + patch.fields["attention"], 500)
        )
        if "permission" in fields:
            asked = fields["permission"]
            fields["permission"] = replace(
                asked, text=SUBAGENT + asked.text, id=f"{session}/{asked.id}"
            )
        else:
            fields["question"] = replace(
                fields["question"], id=f"{session}/{fields['question'].id}"
            )
        return replace(patch, fields=fields)
    asked = (rec.permission if rec.state == "needs_permission" else rec.question) if rec else None
    if asked is None or not asked.id.startswith(f"{session}/"):
        return None
    return Patch(event, state="working")


def _background(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    if rec is None or rec.state != "done":
        return None  # while a turn runs, its end reports the background work
    return Patch(event, fields={"background": _str(payload, "background")})


def _move(state: str, **changes: Any) -> Any:
    """A handler for an event that says no more than the state."""
    return lambda event, payload, rec: Patch(event, state=state, **changes)


_HANDLERS = {
    "session.created": _created,
    "session.inbox.enqueued": _enqueued,
    "session.execution.started": _move("working", skip_if_working=True),
    "session.execution.succeeded": _succeeded,
    "session.execution.failed": _failed,
    "session.execution.interrupted": _move("idle"),
    "permission.asked": _asked,
    "permission.replied": _move("working"),
    "form.created": _form,
    "form.replied": _move("working"),
    "form.cancelled": _move("working"),
    "actl.background": _background,
}
