"""What one Codex hook call means for the agent's record.

Pure, and nothing here may raise: a payload that makes no sense gives None.
"""

from __future__ import annotations

import shlex
from collections.abc import Mapping
from typing import Any

from agentctl_core.harness import prompts
from agentctl_core.kernel import text
from agentctl_core.model.types import Agent, Option, Patch, Permission, Question, QuestionPart

ASK_TOOLS = ("request_user_input_async", "request_user_input")
ASKS = "Codex asks a question"
ID_CAP, ATTENTION_CAP, OUTPUT_CAP = 200, 500, 800
PARTS_CAP, OPTIONS_CAP, LABEL_CAP = 8, 12, 200


def _line(value: Any, limit: int) -> str:
    return prompts.clean(text.one_line(value, limit), limit)


def _part(index: int, raw: Any) -> QuestionPart | None:
    if not isinstance(raw, Mapping):
        return None
    title = _line(raw.get("title") or raw.get("question"), ATTENTION_CAP)
    given = raw.get("options")
    labels = [
        _line(o.get("label") if isinstance(o, Mapping) else o, LABEL_CAP)
        for o in (given if isinstance(given, list) else [])[:OPTIONS_CAP]
        if isinstance(o, (str, Mapping))
    ]
    options = tuple(Option(n, label) for n, label in enumerate(filter(None, labels), 1))
    if not title:
        return None
    return QuestionPart(key=f"q{index}", text=title, options=options, custom=True)


def _asking(event: str, tool_input: Any) -> Patch:
    given = tool_input.get("questions") if isinstance(tool_input, Mapping) else None
    listed = (given if isinstance(given, list) else [])[:PARTS_CAP]
    parts = tuple(p for p in (_part(i, q) for i, q in enumerate(listed)) if p)
    attention = ASKS
    if parts:
        labels = " / ".join(o.label for o in parts[0].options)
        attention = _line(parts[0].text + (f" [{labels}]" if labels else ""), 200)
    fields = {"question": Question(kind="codex", parts=parts), "attention": attention}
    return Patch(event, state="waiting_input", fields=fields)


def _pre_tool(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    tool = prompts.string(payload, "tool_name", ID_CAP)
    if tool in ASK_TOOLS:
        return _asking(event, payload.get("tool_input"))
    asked = rec.permission if rec is not None and rec.state == "needs_permission" else None
    if asked is not None and asked.id == prompts.call_hash(tool, payload.get("tool_input")):
        return None  # a late report of the call that is being asked about
    return Patch(event, state="working", skip_if_working=True)


def _permission(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    tool = prompts.string(payload, "tool_name", ID_CAP) or "tool"
    given = payload.get("tool_input")
    inp = given if isinstance(given, Mapping) else {}
    command = inp.get("command")
    if isinstance(command, list):
        command = shlex.join(map(str, command))
    description = inp.get("description")
    asked = _line(f"{tool}: {command or description or ''}", ATTENTION_CAP)
    whole_of = given
    if isinstance(given, Mapping) and isinstance(command, str) and "command" in given:
        whole_of = {**given, "command": command}
    used = "command" if command else "description"
    permission = Permission(
        text=asked,
        id=prompts.call_hash(tool, given),
        **prompts.approval(payload.get("tool_name"), whole_of, asked, used),
    )
    attention = _line(f"{tool}: {description or command or ''}", ATTENTION_CAP)
    fields = {"attention": attention, "permission": permission}
    return Patch(event, state="needs_permission", fields=fields)


def _stop(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    output = prompts.string(payload, "last_assistant_message", OUTPUT_CAP)
    asked = rec is not None and rec.state == "waiting_input" and rec.question is not None
    if asked and rec.question.kind == "codex" and not output:
        return None  # the turn that only asked: the question stays open
    return Patch(event, state="done", fields={"last_output": output})


def _interrupt(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    return Patch(event, state="idle")


_HANDLERS = {
    "SessionStart": prompts.session_start,
    "UserPromptSubmit": prompts.prompt,
    "PreToolUse": _pre_tool,
    "PermissionRequest": _permission,
    "Stop": _stop,
    "Interrupt": _interrupt,
    "SessionEnd": prompts.session_end,
}


def map_event(event: str, payload: Mapping[str, Any], rec: Agent | None = None) -> Patch | None:
    return prompts.map_event(_HANDLERS, event, payload, rec)


call_hash = prompts.call_hash
