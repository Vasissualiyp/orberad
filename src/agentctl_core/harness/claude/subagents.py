"""Claude's subagents, read from the files beside the session transcript.

`<projects>/<dir>/<session>.jsonl` keeps one `<session>/subagents/agent-<id>.jsonl` (and
`.meta.json`) per subagent. The state comes from the file, never from hooks.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from agentctl_core.harness.base import SubInfo
from agentctl_core.kernel import clock, text
from agentctl_core.kernel.paths import tool_home
from agentctl_core.model.types import Agent

FRESH_S, WINDOW_S, LINGER_S, CAP = 90.0, 6 * 3600.0, 600.0, 20
TAILS = (64 * 1024, 1024 * 1024)
HEAD = 32 * 1024
ENDED = ("end_turn", "stop_sequence", "max_tokens", "refusal")
HANDBACK = "SubagentHandback"
CACHE_CAP = 2000
FILE_NAME = re.compile(r"agent-([A-Za-z0-9_-]+)\.jsonl")
SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")
ID_CAP = 48

_cache: dict[tuple[str, int, int], Any] = {}


def source(rec: Agent) -> str | None:
    """The record's transcript file, else the newest one of its session id."""
    if rec.transcript_path and os.path.isfile(rec.transcript_path):
        return rec.transcript_path
    if not rec.session_id or not SAFE_ID.fullmatch(rec.session_id):
        return None
    if (home := tool_home("CLAUDE_CONFIG_DIR", ".claude")) is None:
        return None
    found = []
    for path in Path(home, "projects").glob(f"*/{rec.session_id}.jsonl"):
        try:
            found.append((path.stat().st_mtime, str(path)))
        except OSError:
            continue
    return max(found)[1] if found else None


def session_dir(path: str) -> str:
    """The directory of a session's side files, also from the file of one of its subagents."""
    file = Path(path)
    return str(file.parent.parent) if file.parent.name == "subagents" else str(file.with_suffix(""))


def _cached(path: str, info: os.stat_result, read: Callable[[], Any]) -> Any:
    key = (path, info.st_mtime_ns, info.st_size)
    if key not in _cache:
        if len(_cache) >= CACHE_CAP:
            _cache.clear()
        _cache[key] = read()
    return _cache[key]


def _rows(data: bytes) -> Iterator[dict[str, Any]]:
    for line in data.split(b"\n"):
        # api-request rows are megabytes and say nothing about the conversation
        if not line.startswith(b"{") or line.startswith(b'{"type":"api'):
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        message = row.get("message") if isinstance(row, dict) else None
        if isinstance(message, dict) and message.get("role") in ("assistant", "user"):
            yield row


def text_of(content: Any, joint: str = " ") -> str:
    if isinstance(content, str):
        return content
    blocks = content if isinstance(content, list) else []
    texts = [b.get("text") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    return joint.join(str(t) for t in texts if t).strip()


def _blocks(row: dict[str, Any]) -> list[dict[str, Any]]:
    content = row["message"].get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def tail_rows(path: str, size: int, windows: tuple[int, ...] = TAILS) -> list[dict[str, Any]]:
    """The message rows at the end; read further back when one row fills the small window."""
    rows: list[dict[str, Any]] = []
    for window in windows:
        start = max(0, size - window)
        with open(path, "rb") as handle:
            handle.seek(start)
            data = handle.read(size - start)
        rows = list(_rows(data.partition(b"\n")[2] if start else data))  # a cut first line
        if rows or not start:
            break
    return rows


def _ending(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """{"busy", "ended", "error", "output"} as the last rows tell it."""
    out = {"busy": False, "ended": False, "error": "", "output": ""}
    if not rows:
        return out
    last = rows[-1]
    message, types = last["message"], {b.get("type") for b in _blocks(last)}
    if message["role"] == "user":
        out["busy"] = "tool_result" in types  # the model is working on a result
    elif last.get("isApiErrorMessage") or last.get("apiError"):
        shown = last.get("apiError") or text_of(message.get("content")) or "API error"
        out["error"] = text.one_line(shown, 500)
    else:
        out["busy"] = "tool_use" in types or message.get("stop_reason") == "tool_use"
        out["ended"] = not out["busy"] and "text" in types and message.get("stop_reason") in ENDED
    for row in reversed(rows):
        if row["message"]["role"] != "assistant":
            continue
        # The handback is how a subagent ends: its result is not work, and nothing follows.
        if any(b.get("type") == "tool_use" and b.get("name") == HANDBACK for b in _blocks(row)):
            out["busy"], out["ended"] = False, True
        if not (row.get("isApiErrorMessage") or row.get("apiError")):
            out["output"] = text.cap(text_of(row["message"].get("content")), 800)[0]
        break
    return out


def _read(path: str, size: int) -> dict[str, Any]:
    """The ending of a subagent file and its opening prompt."""
    with open(path, "rb") as handle:
        head = handle.read(HEAD)
    opening = (
        text.one_line(text_of(row["message"].get("content")), 500)
        for row in _rows(head)
        if row["message"]["role"] == "user" and row.get("type") in (None, "user")
    )
    return {**_ending(tail_rows(path, size)), "prompt": next(opening, "")}


def _meta(path: str) -> tuple[dict[str, Any], float | None]:
    """The subagent's meta file and when it was written."""

    def read() -> dict[str, Any]:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}

    try:
        info = os.stat(path)
        return _cached(path, info, read), info.st_mtime
    except (OSError, ValueError, RecursionError):
        return {}, None


def _info(agent_id: str, path: str, stat: os.stat_result, now: float) -> SubInfo | None:
    found = _cached(path, stat, lambda: _read(path, stat.st_size))
    fresh = now - stat.st_mtime < FRESH_S
    if found["error"]:
        state = "error"
    elif found["busy"] or (fresh and not found["ended"]):
        state = "working"  # a tool in flight writes nothing while it runs
    else:
        state = "done"
    if state != "working" and now - stat.st_mtime > LINGER_S:
        return None
    meta, born = _meta(path.removesuffix(".jsonl") + ".meta.json")
    title = meta.get("description") or meta.get("agentType") or "subagent"
    model = meta.get("model")
    return SubInfo(
        id=agent_id[:ID_CAP],
        state=state,
        title=text.one_line(title, 80),
        prompt=found["prompt"],
        last_output=found["output"],
        model=model if isinstance(model, str) and model else None,
        transcript_path=path,
        started_at=clock.iso(born if born is not None else stat.st_mtime),
        last_event_at=clock.iso(stat.st_mtime),
        attention=found["error"],
    )


def list_for(rec: Agent, now: float) -> tuple[SubInfo, ...]:
    """The subagents worth listing: working ones first, then the newest, at most CAP."""
    path = source(rec)
    if path is None or Path(path).parent.name == "subagents":
        return ()
    found: list[tuple[float, str, SubInfo]] = []
    try:
        entries = list(os.scandir(os.path.join(session_dir(path), "subagents")))
    except OSError:
        return ()
    for entry in entries:
        name = FILE_NAME.fullmatch(entry.name)
        if name is None:
            continue
        try:
            stat = entry.stat()
            if now - stat.st_mtime <= WINDOW_S:
                info = _info(name[1], entry.path, stat, now)
                if info is not None:
                    found.append((stat.st_mtime, info.id, info))
        except (OSError, ValueError):  # one unreadable subagent never breaks a sweep
            continue
    found.sort(key=lambda f: (f[2].state == "working", f[0], f[1]), reverse=True)
    return tuple(info for _, _, info in found[:CAP])
