"""The conversation of a Codex agent, read from its rollout file.

Rows are `{timestamp, type, payload}`. The conversation is in `response_item` rows; of the
`event_msg` rows only a failed task and the token count say something the others do not.
"""

from __future__ import annotations

import glob
import json
import os
import re
from itertools import islice
from typing import Any

from agentctl_core.harness import jsonl, tools, turns
from agentctl_core.kernel.errors import NotFound
from agentctl_core.kernel.paths import tool_home
from agentctl_core.model.types import Agent, TurnPage

DAYS = 14  # newest day directories searched for a session
LIMIT_ERROR = re.compile(
    r"rate_limit|usage_limit|billing|quota|limit_exceeded|insufficient", re.IGNORECASE
)
# User-role messages that no person typed.
INJECTED = (
    "<environment_context>",
    "<user_instructions>",
    "<permissions",
    "# AGENTS.md",
    "<turn_aborted>",
    "<skills_instructions>",
    "<collaboration_mode>",
)
JSON_START, JSON_TRIES = re.compile(r"^[^\S\n]*+\{", re.M), 20
CALLS = ("custom_tool_call", "function_call", "local_shell_call")


def parse_row(line: bytes) -> dict[str, Any] | None:
    head = line[:220]
    if b'"type":"response_item"' not in head:
        if b'"type":"event_msg"' not in head:
            return None
        if b'"task_complete"' not in line[:700] and b'"token_count"' not in line[:700]:
            return None
    return jsonl.parse_object(line)


def _output(output: Any) -> tuple[str, bool]:
    """(text, is_error) of a tool output: a string, text blocks, or with a JSON result block."""
    text = output if isinstance(output, str) else turns.blocks_text(output)
    # "Script completed / Wall time / Output: / {json}": show the output inside the JSON. Only the
    # first few places it could start are tried, as each try reads the rest of the output.
    starts = [m.start() for m in islice(JSON_START.finditer(text), JSON_TRIES)]
    for start in starts if text.rstrip().endswith("}") else ():
        chunk = text[start:].strip()
        try:
            result = json.loads(chunk)
        except (ValueError, RecursionError):
            continue
        if isinstance(result, dict) and ("output" in result or "exit_code" in result):
            code = result.get("exit_code", jsonl.table(result.get("metadata")).get("exit_code"))
            body = result.get("output")
            if body is None:
                body = chunk
            elif not isinstance(body, str):
                body = json.dumps(body, ensure_ascii=False)
            return body, isinstance(code, int) and code != 0
        break
    return text, False


def _call(payload: dict[str, Any]) -> tools.DraftTool:
    kind, raw = payload.get("type"), None
    if kind == "local_shell_call":
        inp = {"command": jsonl.table(payload.get("action")).get("command")}
    elif kind == "custom_tool_call":
        raw = payload.get("input")
        inp = {"input": raw}
    else:
        raw = payload.get("arguments")
        try:
            inp = json.loads(raw) if isinstance(raw, str) else raw or {}
        except (ValueError, RecursionError):
            inp = {"arguments": raw}
        if not isinstance(inp, dict):
            inp = {"arguments": inp}
    name = payload.get("name") or ("shell" if kind == "local_shell_call" else "tool")
    return tools.tool(payload.get("call_id") or payload.get("id"), name, inp, raw)


class CodexAssembler:
    """Rollout rows into turns. An assistant turn ends at a message or a tool result."""

    def __init__(self) -> None:
        self.drafts: list[turns.Draft] = []
        self.tools: dict[str, tuple[turns.Draft, tools.DraftTool]] = {}
        self.current: turns.Draft | None = None
        self.last: turns.Draft | None = None
        self.open_start: int | None = None

    def _add(
        self, row: dict[str, Any], start: int, end: int, role: str, **values: Any
    ) -> turns.Draft:
        draft = turns.Draft(
            id=f"x:{start}",
            ts=turns.iso(row.get("timestamp")),
            role=role,
            start=start,
            end=end,
            touched=end,
            meta={"source_row": row.get("type")},
            **values,
        )
        self.drafts.append(draft)
        return draft

    def _assistant(self, row: dict[str, Any], start: int, end: int) -> turns.Draft:
        if self.current is None:
            self.current = self._add(row, start, end, "assistant")
        self.current.end = self.current.touched = end
        self.last = self.current
        return self.current

    def feed(self, row: dict[str, Any], start: int, end: int) -> None:
        payload = jsonl.table(row.get("payload"))
        kind = payload.get("type")
        if row.get("type") == "event_msg":
            self._event(row, payload, start, end)
        elif row.get("type") != "response_item":
            return
        elif kind == "message":
            self._message(row, payload, start, end)
        elif kind == "reasoning":
            draft = self._assistant(row, start, end)
            summary = payload.get("summary")
            blocks = summary if isinstance(summary, list) else []
            said = " ".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict))
            if said.strip():
                draft.thinking += said
        elif kind in CALLS:
            draft = self._assistant(row, start, end)
            call = _call(payload)
            draft.tools.append(call)
            if call.id:
                self.tools[call.id] = (draft, call)
        elif kind in tuple(f"{name}_output" for name in CALLS):
            entry = self.tools.get(str(payload.get("call_id")))
            if entry:
                draft, call = entry
                call.text, call.is_error = _output(payload.get("output"))
                call.nbytes = len(call.text.encode("utf-8", "replace"))
                draft.touched = end
                self.current = None

    def _message(self, row: dict, payload: dict, start: int, end: int) -> None:
        role, said = payload.get("role"), turns.blocks_text(payload.get("content"))
        if role == "assistant":
            draft = self._assistant(row, start, end)
            if said:
                draft.text = f"{draft.text}\n\n{said}" if draft.text else said
            return
        self.current = None
        head = said.lstrip()
        if not head:
            return
        if role == "developer" or head.startswith(INJECTED):
            marker = "interrupted" if head.startswith("<turn_aborted>") else None
            self._add(row, start, end, "event", text=said, marker=marker)
        else:
            self._add(row, start, end, "user", text=said)

    def _event(self, row: dict, payload: dict, start: int, end: int) -> None:
        kind, error = payload.get("type"), payload.get("error")
        if kind == "task_complete" and isinstance(error, dict):
            self.current = None
            what = f"{error.get('codex_error_info') or ''} {error.get('message') or ''}"
            marker = "limit" if LIMIT_ERROR.search(what) else "api_error"
            said = str(error.get("message") or "Codex task failed")
            self._add(row, start, end, "event", text=said, marker=marker)
        elif kind == "token_count" and self.last is not None:
            usage = jsonl.table(jsonl.table(payload.get("info")).get("last_token_usage"))
            count = usage.get("output_tokens")
            if isinstance(count, int):
                self.last.meta["tokens_out"] = self.last.meta.get("tokens_out", 0) + count
                self.last.touched = end

    def finish(self) -> list[turns.Draft]:
        opened = turns.open_turn(self.drafts)
        self.open_start = opened.start if opened else None
        return [
            d
            for d in self.drafts
            if d.role != "assistant" or d.text.strip() or d.tools or d.thinking.strip()
        ]


def source(rec: Agent) -> str | None:
    """The rollout file of a record: the one its hooks named, else found by session id."""
    if rec.transcript_path and os.path.isfile(rec.transcript_path):
        return rec.transcript_path
    session = rec.session_id or ""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session):
        return None
    if (home := tool_home("CODEX_HOME", ".codex")) is None:
        return None
    days = glob.glob(os.path.join(glob.escape(str(home / "sessions")), "*", "*", "*"))
    for day in sorted(days, reverse=True)[:DAYS]:
        found = glob.glob(os.path.join(glob.escape(day), f"rollout-*{session}*.jsonl"))
        if found:
            return max(found)
    return None


def page(
    rec: Agent, cursor: str | None, limit: int, before: str | None, around: str | None
) -> TurnPage:
    limit = turns.clamp(limit)
    path = source(rec)
    if path is not None:
        try:
            if around:
                raw = jsonl.around(path, CodexAssembler, parse_row, around, limit)
            else:
                raw = jsonl.page(
                    path, CodexAssembler, parse_row, since=cursor, before=before, limit=limit
                )
            since = None if raw.reset or around else cursor
            return turns.respond(rec, raw, since=since, before=before, live_turns=not around)
        except OSError:
            if rec.state == "dead":
                raise NotFound("the conversation file cannot be read") from None
    if around:
        raise NotFound("turn not found")
    return turns.screen_page(rec, cursor, before=before)


def tool_output(rec: Agent, ref: str) -> dict[str, Any]:
    """The whole output of one tool call, `ref` being "<turn id>/<call id>"."""
    turn_id, _, call_id = ref.partition("/")
    path = source(rec)
    found = None
    if path is not None:
        try:
            draft, _ = jsonl.locate(path, CodexAssembler, parse_row, turn_id)
            found = next((t for t in draft.tools if t.id == call_id and t.text is not None), None)
        except (OSError, ValueError):
            found = None
    if found is None:
        raise NotFound("no output of this tool call")
    return tools.full_output(found)
