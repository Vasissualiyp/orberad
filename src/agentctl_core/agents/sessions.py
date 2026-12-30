"""Past and present sessions of the harnesses, read from the files they keep."""

from __future__ import annotations

import contextlib
import glob
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from agentctl_core.agents import records
from agentctl_core.harness.opencode import store
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.kernel.paths import expand_user, tool_home
from agentctl_core.model import ids
from agentctl_core.model.types import Session, SessionList

NEWEST = 1000
HEAD = TAIL = 64 * 1024
CODEX_HEAD = 256 * 1024  # its first row holds the instructions and can be long
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def files(kind: str) -> list[tuple[float, int, str]]:
    """(mtime, size, path) of every session file of `kind`, newest first."""
    if kind == "claude":
        variable, default = "CLAUDE_CONFIG_DIR", ".claude"
        below, pattern = "projects", "*/*.jsonl"
    else:
        variable, default = "CODEX_HOME", ".codex"
        below, pattern = "sessions", "*/*/*/rollout-*.jsonl"
    if (home := tool_home(variable, default)) is None:
        return []
    root = home / below
    found = []
    for path in glob.glob(os.path.join(glob.escape(str(root)), pattern)):
        with contextlib.suppress(OSError):
            info = os.stat(path)
            found.append((info.st_mtime, info.st_size, path))
    return sorted(found, reverse=True)


def session_id(kind: str, path: str) -> str:
    stem = Path(path).stem
    found = UUID.findall(stem) if kind == "codex" else [stem]
    return found[-1] if found else ""


def opencode_db() -> sqlite3.Connection:
    settings = records.context().config.section("harness.opencode")
    return store.connect(store.db_path(settings))


def _rows(path: str, head: int) -> list[dict[str, Any]]:
    """The rows in the first and last chunk of a file; a line cut at a chunk edge is skipped."""
    with open(path, "rb") as handle:
        data = handle.read(head)
        size = handle.seek(0, 2)
        if size > head:
            handle.seek(max(head, size - TAIL))
            data += b"\n" + handle.read()
    rows = []
    for line in data.splitlines():
        with contextlib.suppress(ValueError, RecursionError):
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _typed(content: Any) -> str:
    """What a person typed, on one line; "" for markup and injected context."""
    if isinstance(content, list):
        texts = (b.get("text") for b in content if isinstance(b, dict))
        content = next((t for t in texts if isinstance(t, str)), "")
    text = " ".join(content.split()) if isinstance(content, str) else ""
    return "" if text.startswith(("<", "# AGENTS.md")) else text[:80]


def _claude(path: str) -> dict[str, str] | None:
    rows = _rows(path, HEAD)
    if any(r.get("isSidechain") is True for r in rows[:5]):
        return None
    cwd = next((r["cwd"] for r in rows if isinstance(r.get("cwd"), str)), "")
    given, first = "", ""
    for row in rows:
        kind, message = row.get("type"), row.get("message")
        if kind in ("summary", "ai-title", "custom-title"):
            given = row.get("summary") or row.get("aiTitle") or row.get("customTitle") or given
        elif not first and kind == "user" and not row.get("isMeta") and isinstance(message, dict):
            first = _typed(message.get("content"))
    return {"cwd": cwd, "title": str(given or first)} if cwd else None


def _codex(path: str) -> dict[str, str] | None:
    cwd, first = "", ""
    for row in _rows(path, CODEX_HEAD):
        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        if row.get("type") == "session_meta":
            cwd = str(payload.get("cwd") or "")
        elif not first and payload.get("type") == "message" and payload.get("role") == "user":
            first = _typed(payload.get("content"))
    return {"cwd": cwd, "title": first} if cwd and first else None


def _file_sessions(kind: str, host: str) -> tuple[list[Session], bool]:
    found, out = files(kind), []
    for mtime, _, path in found[:NEWEST]:
        try:
            row = (_claude if kind == "claude" else _codex)(path)
        except OSError:
            continue
        sid = session_id(kind, path)
        if row and sid:
            title = redact.text(row["title"])[:80]
            out.append(Session(kind, host, sid, row["cwd"], title, iso(mtime)))
    return out, len(found) > NEWEST


def _opencode_sessions(host: str) -> tuple[list[Session], bool]:
    query = (
        "SELECT id, directory, title, time_updated FROM session_v2 WHERE parent_id IS NULL "
        "ORDER BY time_updated DESC LIMIT ?"
    )
    try:
        with contextlib.closing(opencode_db()) as db:
            rows = db.execute(query, (NEWEST + 1,)).fetchall()
    except (sqlite3.Error, HarnessError, OSError):
        return [], False
    out = [
        Session(
            "opencode",
            host,
            r["id"],
            r["directory"] or "",
            redact.text(r["title"] or "")[:80],
            iso((r["time_updated"] or 0) / 1000),
        )
        for r in rows[:NEWEST]
    ]
    return out, len(rows) > NEWEST


def _all(kind: str | None) -> tuple[dict[tuple[str, str], Session], bool]:
    """Sessions by (kind, id): those of the files, overridden by the agents that hold one."""
    ctx = records.context()
    rows, partial = [], False
    for name in ("claude", "codex", "opencode"):
        if kind not in (None, name):
            continue
        if name == "opencode":
            found, cut = _opencode_sessions(ctx.host)
        else:
            found, cut = _file_sessions(name, ctx.host)
        rows, partial = rows + found, partial or cut
    out = {(s.kind, s.session_id): s for s in rows}
    for rec in records.list_agents():
        if rec.session_id and not rec.parent and kind in (None, rec.kind):
            old = out.get((rec.kind, rec.session_id))
            title = redact.text(records.card(rec).title) or (old.title if old else "")
            ts = rec.last_event_at or (old.ts if old else "")
            ref = ids.ref(rec.host, rec.key)
            entry = Session(rec.kind, rec.host, rec.session_id, rec.cwd, title, ts, ref)
            out[(rec.kind, rec.session_id)] = entry
    return out, partial


def sessions(
    *,
    host: str | None = None,
    kind: str | None = None,
    cwd: str | None = None,
    query: str | None = None,
    limit: int = 50,
) -> SessionList:
    if host not in (None, records.context().host):
        raise Refused("unsupported", "other machines are planned")
    found, partial = _all(kind)
    folder = expand_user(cwd).rstrip("/") if cwd else None
    needle = (query or "").lower()
    rows = [
        s
        for s in found.values()
        if (folder is None or f"{s.cwd}/".startswith(f"{folder}/"))
        and needle in f"{s.title}\n{s.cwd}\n{s.session_id}".lower()
    ]
    rows.sort(key=lambda s: (s.ts, s.session_id), reverse=True)
    limit = max(1, min(limit, 200))
    return SessionList(tuple(rows[:limit]), partial or len(rows) > limit)
