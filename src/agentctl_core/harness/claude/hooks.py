"""What one Claude Code hook call means for the agent's record.

Pure apart from reading the tail of the transcript on Stop. Nothing here may raise: a payload that
makes no sense gives None.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Mapping
from typing import Any

from agentctl_core.harness import prompts
from agentctl_core.harness.claude import questions, subagents
from agentctl_core.harness.claude.questions import ASKS
from agentctl_core.kernel import text
from agentctl_core.model.types import Agent, Limit, Patch, Permission, Question

TAIL_BYTES = 64 * 1024
ASK_TOOL = "AskUserQuestion"
IDLE_REMINDER = re.compile(r"waiting for your input", re.I)
AUTH_ERROR = re.compile(r"auth|login|credential|unauthori|oauth|api[_ ]?key", re.I)
LIMIT_TEXT = {"rate_limit": "usage limit", "billing_error": "billing: usage credits exhausted"}
ID_CAP, PATH_CAP, ATTENTION_CAP, OUTPUT_CAP = 200, 4096, 500, 800


def _waiting_on_dialog(event: str, question: Question | None) -> Patch:
    # A question without parts still marks that the dialog is open, so that the notification
    # Claude sends for it is not taken for a permission prompt.
    fields = {
        "attention": questions.attention(question) if question else ASKS,
        "question": question or Question(kind="claude", parts=()),
    }
    return Patch(event, state="waiting_input", fields=fields)


def _pre_tool(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    tool = payload.get("tool_name")
    if tool == ASK_TOOL:
        return _waiting_on_dialog(event, questions.from_ask(payload.get("tool_input")))
    # Async hooks may arrive out of order: the start of the call that is asking changes nothing.
    asking = rec.permission if rec is not None and rec.state == "needs_permission" else None
    if asking and asking.id == prompts.call_hash(str(tool or ""), payload.get("tool_input")):
        return None
    return Patch(event, state="working", skip_if_working=True)


def _permission(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    name = prompts.string(payload, "tool_name", ID_CAP)
    if name == ASK_TOOL:
        return None  # the question dialog, stored by its PreToolUse
    tool_input = payload.get("tool_input")
    values = tool_input if isinstance(tool_input, Mapping) else {}
    keys = ("command", "file_path", "description")
    used = next((k for k in keys if isinstance(values.get(k), str) and values[k]), "")
    shown = f"{name or 'tool'}: {values[used]}" if used else name or "tool"
    asked = prompts.clean(shown, ATTENTION_CAP)
    permission = Permission(
        text=asked,
        id=prompts.call_hash(str(payload.get("tool_name") or ""), tool_input),
        **prompts.approval(payload.get("tool_name"), tool_input, asked, used),
    )
    fields = {
        "attention": prompts.clean(" ".join(shown.split()), ATTENTION_CAP),
        "permission": permission,
    }
    return Patch(event, state="needs_permission", fields=fields)


def _post_tool(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    if payload.get("tool_name") != ASK_TOOL:
        return None
    return Patch(event, state="working")


def _notification(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    message = prompts.clean(text.plain(payload.get("message")), ATTENTION_CAP)
    # Claude sends an idle reminder a while after every finished turn: not a question.
    if payload.get("notification_type") == "idle_prompt" or IDLE_REMINDER.search(message):
        return None
    if rec is not None and rec.state == "needs_permission":
        return None  # the PermissionRequest hook said more than this can
    lower = message.lower()
    waiting = rec is not None and rec.state == "waiting_input"
    dialog = waiting and rec.question is not None and rec.question.kind == "claude"
    prompt = payload.get("notification_type") == "permission_prompt"
    if dialog and (prompt or "permission" in lower):
        return None  # no real permission prompt can appear over the question dialog
    if ASK_TOOL.lower() in lower:
        if waiting and rec.attention:
            return None  # the question itself is stored already
        return _waiting_on_dialog(event, None)
    state = "needs_permission" if "permission" in lower else "waiting_input"
    return Patch(event, state=state, fields={"attention": message})


def last_assistant(path: str) -> str:
    """The newest assistant text within the last 64 KiB of a transcript, else ""."""
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):  # a path naming a pipe must not stall the hook
            return ""
        rows = subagents.tail_rows(path, info.st_size, (TAIL_BYTES,))
    except (OSError, ValueError):
        return ""
    for row in reversed(rows):
        mine = row["message"]["role"] == "assistant" and not row.get("isSidechain")
        if mine and (said := subagents.text_of(row["message"].get("content"), "\n")):
            return said
    return ""


def _background(tasks: Any) -> str:
    """ "1 shell · 1 monitor" or "2 tasks" from the Stop payload's background_tasks."""
    kinds: dict[str, int] = {}
    for task in tasks if isinstance(tasks, list) else []:
        kind = (task.get("type") or task.get("kind")) if isinstance(task, Mapping) else None
        kind = (
            prompts.clean(kind.replace("_", " "), 30) if isinstance(kind, str) and kind else "task"
        )
        kinds[kind] = kinds.get(kind, 0) + 1
    words = (f"{n} {kind}{'s' if n > 1 else ''}" for kind, n in kinds.items())
    return prompts.clean(" · ".join(words), OUTPUT_CAP)


def _stop(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    output = prompts.string(payload, "last_assistant_message", OUTPUT_CAP)
    if not output:
        path = prompts.string(payload, "transcript_path", PATH_CAP)
        path = path or (rec.transcript_path if rec is not None else None)
        if path:
            output = prompts.clean(last_assistant(path), OUTPUT_CAP)
    background = _background(payload.get("background_tasks"))
    return Patch(event, state="done", fields={"last_output": output, "background": background})


def _stop_failure(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    error = text.plain(payload.get("error"))
    if error in LIMIT_TEXT:
        shown = LIMIT_TEXT[error]
        fields = {"attention": shown, "limit": Limit(text=shown)}
        return Patch(event, state="limited", fields=fields)
    details = text.plain(payload.get("error_details"))
    auth = AUTH_ERROR.search(f"{error} {details}")
    fields = {
        "attention": prompts.clean(error or details or "Agent failed", ATTENTION_CAP),
        "error_kind": "auth" if auth else None,
    }
    return Patch(event, state="error", fields=fields)


_HANDLERS = {
    "SessionStart": prompts.session_start,
    "UserPromptSubmit": prompts.prompt,
    "PreToolUse": _pre_tool,
    "PostToolUse": _post_tool,
    "PermissionRequest": _permission,
    "Notification": _notification,
    "Stop": _stop,
    "StopFailure": _stop_failure,
    "SessionEnd": prompts.session_end,
}


def map_event(event: str, payload: Mapping[str, Any], rec: Agent | None = None) -> Patch | None:
    return prompts.map_event(_HANDLERS, event, payload, rec)


call_hash = prompts.call_hash
