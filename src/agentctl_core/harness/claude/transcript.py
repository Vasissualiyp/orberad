"""Claude's session file (JSONL) as normalized turns.

One model message is written as several rows that share `message.id`; a tool result arrives in a
later user row. Rows that are not part of the conversation (api requests, modes) are skipped.
"""

from __future__ import annotations

import os
import re
from typing import Any

from agentctl_core.harness import jsonl, tools, turns
from agentctl_core.harness.claude.subagents import ID_CAP, SAFE_ID, session_dir, source
from agentctl_core.kernel import redact
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Agent

SKIP = frozenset(
    b"api-request api-request-blob api-request-shape atis-latch last-prompt mode permission-mode "
    b"ai-title file-history-snapshot file-history-delta agent-name cost-state relocated "
    b"worktree-state custom-title summary".split()
)
BACKGROUND_DONE = ("completed", "killed", "failed", "stopped", "cancelled", "error")
LIMIT_ERROR = re.compile(r"rate_limit|usage_limit|billing|quota|limit_exceeded|insufficient", re.I)
PERSISTED = re.compile(
    r"<persisted-output>\s*Output too large \(([\d.]+)\s*([KMG]?B)\)\.\s*"
    r"Full output saved to:\s*(\S+)"
)
UNITS = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}
TYPED = ("typed", "queued", "sdk", "suggestion_accepted")


def parse_row(line: bytes) -> dict[str, Any] | None:
    """A row of the conversation; the others are recognised cheaply, as some are megabytes."""
    if line.startswith(b'{"type":"') and line[9:60].split(b'"', 1)[0] in SKIP:
        return None
    if b'"type":"attachment","uuid"' in line and b'"type":"queued_command"' not in line[:600]:
        return None
    return jsonl.parse_object(line)


def _tag(text: str, name: str) -> str:
    # not a regular expression: many opening tags without a closing one take it quadratic time
    _, opened, rest = text.partition(f"<{name}>")
    said, closed, _ = rest.partition(f"</{name}>")
    return said.strip() if opened and closed else ""


def classify(row: dict[str, Any], text: str) -> tuple[str, str | None, str] | None:
    """(role, marker, text) of what a user row says; None for rows that show nothing."""
    start = text.lstrip()
    if row.get("isCompactSummary"):
        return "event", "compact", "Conversation compacted. " + text
    if start.startswith("[Request interrupted by user"):
        return "event", "interrupted", start
    if start.startswith("<task-notification>"):
        done = _tag(start, "status") in BACKGROUND_DONE
        shown = _tag(start, "summary") or start.split("\n")[0][:200]
        return "event", "background_done" if done else None, shown
    if start.startswith("<local-command-caveat>"):
        return None
    command = re.match(r"<command-name>\s*(\S+?)\s*</command-name>", start)
    if command:
        return "event", None, f"{command[1]} {_tag(start, 'command-args')}".strip()
    output = re.match(r"<local-command-stdout>(.*?)(?:</local-command-stdout>|$)", start, re.S)
    if output:
        return ("event", None, output[1].strip()) if output[1].strip() else None
    injected = ("<system-reminder>", "<user-prompt-submit-hook>", "<command-message>")
    if start.startswith(injected) or row.get("isMeta"):
        return "event", None, text
    origin = jsonl.table(row.get("origin")).get("kind")
    if origin not in (None, "human") and row.get("promptSource") not in TYPED:
        return "event", None, text  # another agent, or the harness continuing by itself
    return "user", None, text


def _draft(ident: str, ts: Any, role: str, at: tuple[int, int], **fields: Any) -> turns.Draft:
    start, end = at
    place = {"start": start, "end": end, "touched": end}
    return turns.Draft(id=f"c:{start}:{ident}", ts=turns.iso(ts), role=role, **place, **fields)


class ClaudeAssembler:
    """Rows of a session or subagent file into drafts: `feed` in file order, then `finish`."""

    def __init__(self, path: str, host: str) -> None:
        self.directory, self.host = session_dir(path), host
        self.sidechain = os.path.basename(os.path.dirname(path)) == "subagents"
        self.drafts: list[turns.Draft] = []
        self.tools: dict[str, tuple[turns.Draft, tools.DraftTool]] = {}
        self.current: turns.Draft | None = None  # the assistant message rows still join
        self.queue: list[tuple[str, Any, int, int]] = []  # typed, not yet delivered
        self.open_start: int | None = None

    def _add(self, row, at, role, text="", marker=None, **meta) -> turns.Draft:
        uuid8 = str(row.get("uuid") or "")[:8] or "x"
        stamp = row.get("timestamp")
        self.drafts.append(_draft(uuid8, stamp, role, at, text=text, marker=marker, meta=meta))
        return self.drafts[-1]

    def feed(self, row: dict[str, Any], start: int, end: int) -> None:
        if row.get("isSidechain") is True and not self.sidechain:
            return
        kind, at = row.get("type"), (start, end)
        if kind == "assistant":
            self._assistant(row, at)
        elif kind == "user":
            self._user(row, at)
        elif kind == "attachment":
            self._queued(row, at)
        elif kind == "system":
            content = row.get("content")
            informs = row.get("subtype") == "informational"
            if informs and isinstance(content, str) and content.strip():
                self.current = None
                self._add(row, at, "event", content, source_row="system")
        elif kind == "queue-operation":
            operation, content = row.get("operation"), row.get("content")
            if operation == "enqueue" and isinstance(content, str):
                self.queue.append((content, row.get("timestamp"), start, end))
            elif operation == "dequeue" and self.queue:
                self.queue.pop(0)
            elif operation == "remove":
                self._unqueue(content)

    def _unqueue(self, text: Any) -> None:
        for index, item in enumerate(self.queue):
            if item[0] == text:
                del self.queue[index]
                return

    def _queued(self, row: dict[str, Any], at: tuple[int, int]) -> None:
        """A message typed while a turn ran, delivered in the middle of it."""
        attached = jsonl.table(row.get("attachment"))
        prompt = attached.get("prompt")
        if attached.get("type") != "queued_command" or not isinstance(prompt, str):
            return
        if jsonl.table(attached.get("origin")).get("kind", "human") not in ("human", None):
            return
        self._unqueue(prompt)
        self.current = None
        draft = self._add(row, at, "user", prompt, source_row="queued_command")
        draft.ts = turns.iso(attached.get("timestamp")) or draft.ts

    def _api_error(self, row: dict[str, Any], at: tuple[int, int]) -> None:
        said = turns.blocks_text(jsonl.table(row.get("message")).get("content"))
        said = said or str(row.get("error") or row.get("apiError") or "API error")
        error = str(row.get("apiError") or row.get("error") or "")
        reset = jsonl.table(jsonl.table(row.get("apiErrorParams")).get("rate_limit_info")).get(
            "resetsAt"
        )
        extra = {"reset_at": reset} if isinstance(reset, int | float) else {}
        marker = "limit" if LIMIT_ERROR.search(error + said) else "api_error"
        self.current = None
        self._add(row, at, "event", said, marker, source_row="assistant", **extra)

    def _assistant(self, row: dict[str, Any], at: tuple[int, int]) -> None:
        if row.get("isApiErrorMessage"):
            self._api_error(row, at)
            return
        message = jsonl.table(row.get("message"))
        ident = str(message.get("id") or "")
        draft = self.current
        if draft is None or not ident or draft.key != ident:
            draft = self._add(row, at, "assistant", source_row="assistant")
            draft.key, self.current = ident, draft
        draft.end = draft.touched = at[1]
        model = message.get("model")
        if model and model != "<synthetic>":
            draft.meta["model"] = model
        out = jsonl.table(message.get("usage")).get("output_tokens")
        if isinstance(out, int):
            draft.meta["tokens_out"] = max(draft.meta.get("tokens_out") or 0, out)
        content = message.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        for block in content if isinstance(content, list) else []:
            self._block(draft, jsonl.table(block))

    def _block(self, draft: turns.Draft, block: dict[str, Any]) -> None:
        kind = block.get("type")
        if kind == "text" and block.get("text"):
            draft.text += ("\n\n" if draft.text else "") + str(block["text"])
        elif kind == "thinking" and str(block.get("thinking") or "").strip():
            draft.thinking += str(block["thinking"])
        elif kind == "tool_use":
            tool = tools.tool(block.get("id"), block.get("name"), block.get("input"))
            draft.tools.append(tool)
            if block.get("id"):
                self.tools[block["id"]] = (draft, tool)
            if tool.background and not draft.marker:
                draft.marker = "background_started"

    def _result(self, block: dict[str, Any], row: dict[str, Any], end: int) -> None:
        entry = self.tools.get(str(block.get("tool_use_id")))
        if entry is None:
            return
        draft, tool = entry
        draft.touched = max(draft.touched, end)
        said = turns.blocks_text(block.get("content"))
        persisted = PERSISTED.match(said)
        if persisted:
            tool.full_path = persisted[3]
            try:
                tool.nbytes = int(float(persisted[1]) * UNITS[persisted[2]])
            except ValueError:
                tool.nbytes = None
            if "Preview (first" in said:
                said = said.split("):\n", 1)[-1].replace("</persisted-output>", "").rstrip()
        result = jsonl.table(row.get("toolUseResult"))
        tool.text = said
        tool.is_error = bool(block.get("is_error") or result.get("interrupted"))
        if tool.name in ("Task", "Agent"):
            self._link(tool, str(result.get("agentId") or ""))

    def _link(self, tool: tools.DraftTool, agent: str) -> None:
        path = os.path.join(self.directory, "subagents", f"agent-{agent}.jsonl")
        if SAFE_ID.fullmatch(agent) and os.path.isfile(path):
            title = str(tool.input.get("description") or "") or tools.tool_summary(
                tool.name, tool.input
            )
            ref = f"{self.host}/claude-sub-{agent[:ID_CAP]}"
            tool.subagent = {"ref": ref, "title": redact.text(title)}

    def _user(self, row: dict[str, Any], at: tuple[int, int]) -> None:
        content = jsonl.table(row.get("message")).get("content")
        if isinstance(content, list):
            rest = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self._result(block, row, at[1])
                else:
                    rest.append(block)
            said = turns.blocks_text(rest)
            if not said.strip():
                return
        elif isinstance(content, str):
            said = content
        else:
            return
        self.current = None
        found = classify(row, said)
        if found is None:
            return
        role, marker, said = found
        if role == "user":
            self._unqueue(said)
        self._add(row, at, role, said, marker, source_row="user")

    def finish(self) -> list[turns.Draft]:
        opened = turns.open_turn(self.drafts)
        self.open_start = None if opened is None else opened.start
        out = [
            d
            for d in self.drafts
            if d.role != "assistant" or d.text.strip() or d.tools or d.thinking.strip()
        ]
        last_user = max((d.start for d in out if d.role == "user"), default=-1)
        for said, ts, start, end in self.queue:
            # Already delivered (the row's text may differ), or a notice of the harness itself.
            if start < last_user or said.lstrip().startswith("<"):
                continue
            meta = {"source_row": "queue-operation"}
            fields = {"text": said, "marker": "queued", "meta": meta}
            out.append(_draft("queued", ts, "event", (start, end), **fields))
        return out


def page(rec: Agent, cursor: str | None, limit: int, before: str | None, around: str | None):
    path = source(rec)
    if path is None and around:
        raise NotFound("turn not found")
    if path is None:
        return turns.screen_page(rec, cursor, before=before)
    make = lambda: ClaudeAssembler(path, rec.host)  # noqa: E731
    sidechain, size = make().sidechain, turns.clamp(limit)
    try:
        if around:
            raw = jsonl.around(path, make, parse_row, around, size)
            return turns.respond(rec, raw, since=None, before=None, live_turns=False)
        raw = jsonl.page(path, make, parse_row, since=cursor, before=before, limit=size)
    except OSError:
        if rec.state == "dead" or sidechain or around:
            raise NotFound("the transcript cannot be read") from None
        return turns.screen_page(rec, cursor, before=before)
    return turns.respond(rec, raw, since=cursor, before=before, live_turns=not sidechain)


def tool_output(rec: Agent, ref: str) -> dict[str, Any]:
    """The whole output of one tool call; `ref` is "<turn id>/<tool id>"."""
    turn_id, _, tool_id = str(ref).rpartition("/")
    path, missing = source(rec), NotFound("tool output not found")
    if path is None or not turn_id or not tool_id:
        raise missing
    try:
        make = lambda: ClaudeAssembler(path, rec.host)  # noqa: E731
        turn, later = jsonl.locate(path, make, parse_row, turn_id)
        turn = next((d for d in later if d.id == turn_id), turn)  # with the results that follow
        tool = next((t for t in turn.tools if t.id == tool_id), None)
        if tool is None:
            raise missing
        # A persisted output is read only from the session's own tool-results directory.
        saved = os.path.realpath(tool.full_path) if tool.full_path else ""
        own = os.path.realpath(os.path.join(session_dir(path), "tool-results"))
        if (
            saved
            and os.path.dirname(saved) == own
            and os.path.isfile(saved)
            and not tools.hidden(tool)
        ):
            with open(saved, "rb") as handle:
                said = handle.read(tools.CAP_TOOL + 1).decode("utf-8", "replace")
            return tools.full_output(tool, said, os.path.getsize(saved))
        return tools.full_output(tool)
    except (OSError, ValueError):
        raise missing from None
