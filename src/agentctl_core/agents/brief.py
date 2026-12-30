"""What one agent is doing."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from agentctl_core.agents import records
from agentctl_core.harness import registry
from agentctl_core.kernel import redact
from agentctl_core.kernel.errors import ActlError
from agentctl_core.kernel.text import cap, one_line
from agentctl_core.model import ids, state
from agentctl_core.model.types import Agent, Brief, Turn

TURNS, TOOLS, FILES = 40, 5, 15
_PATH_KEYS = ("file_path", "path", "filePath", "notebook_path", "filename", "file")
_PATCHED = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", re.M)


def brief(ref: str | Agent) -> Brief:
    """From the record and the newest turns; the record alone when there is no conversation."""
    rec = records.fetch(ref)
    try:
        page = registry.get(rec.kind).transcript(rec, None, TURNS)
    except (ActlError, OSError, ValueError):
        return derive(rec, ())
    return derive(rec, page.turns, page.source)


def derive(rec: Agent, turns: Sequence[Turn], source: str = "record") -> Brief:
    return Brief(
        ids.ref(rec.host, rec.key),
        rec.state,
        state.word(rec),
        rec.state_since,
        task=redact.text(rec.task),
        last_prompt=redact.text(rec.last_prompt),
        now=cap(_now(rec, turns), 200)[0],
        blocked_on=_blocked_on(rec),
        last_tools=tuple(
            {"name": t.name, "summary": redact.text(t.summary), "kind": t.kind}
            | {"is_error": bool(t.output and t.output.is_error)}
            for t in [t for turn in turns for t in turn.tools][-TOOLS:][::-1]
        ),
        files_touched=_files_touched(turns),
        source=source,
    )


def _now(rec: Agent, turns: Sequence[Turn]) -> str:
    for turn in reversed(turns):
        if turn.role == "assistant" and turn.tools:
            return redact.text(turn.tools[-1].summary)
        if turn.role == "assistant" and turn.text.strip():
            return redact.text(turn.text).strip().splitlines()[-1]
    lines = redact.text(rec.last_output).strip().splitlines()
    return lines[-1] if lines else ""


def _blocked_on(rec: Agent) -> dict[str, Any] | None:
    options, extra, text = (), {}, rec.attention
    if rec.state == "needs_permission":
        kind, asked = "permission", rec.permission
        if asked:
            text, options = asked.text or text, asked.options
    elif rec.state == "waiting_input":
        kind, asked = "question", rec.question
        if asked and asked.parts:
            text = " / ".join(p.text for p in asked.parts)
            options = asked.parts[0].options
    elif rec.state == "limited":
        kind = "limit"
        if rec.limit:
            text, extra = rec.limit.text or text, {"reset_at": rec.limit.reset_at}
    elif rec.state == "error":
        kind = "error"
    elif rec.state == "done" and rec.background:
        kind, text = "background", rec.background
    else:
        return None
    if options:
        extra["options"] = [{"n": o.n, "label": redact.text(o.label)} for o in options]
    return {"type": kind, "text": cap(redact.text(text), 500)[0], **extra}


def _files_touched(turns: Sequence[Turn]) -> tuple[dict[str, Any], ...]:
    """Edits and writes first, then reads, each group newest first."""
    changed: dict[str, str] = {}
    read: dict[str, str] = {}
    for tool in reversed([t for turn in turns for t in turn.tools]):
        if tool.kind not in ("edit", "read") or (tool.output and tool.output.is_error):
            continue
        paths = _PATCHED.findall(tool.diff or "")
        if not paths:
            named = (tool.input.get(k) for k in _PATH_KEYS)
            paths = [next((p for p in named if isinstance(p, str)), "")]
        for path in (one_line(p, 600) for p in paths):
            if not path or path == redact.HIDDEN or redact.path_hidden(path):
                continue
            if tool.kind == "read":
                read.setdefault(path, "read")
            else:
                changed.setdefault(path, "write" if tool.name.lower() == "write" else "edit")
    rows = [*changed.items(), *((p, op) for p, op in read.items() if p not in changed)]
    return tuple({"path": redact.text(p), "op": op} for p, op in rows[:FILES])
