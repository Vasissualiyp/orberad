"""The conversation and the subagents, read from opencode's SQLite database, read-only.

The schema is opencode's own: it is checked on every open, and whatever cannot be read falls back
to the screen. One turn per message; a position is the message's `seq`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from agentctl_core.harness import jsonl
from agentctl_core.harness.base import SubInfo
from agentctl_core.kernel import clock, config, redact, text
from agentctl_core.kernel.errors import HarnessError, NoHome, NotFound
from agentctl_core.kernel.paths import Paths, expand_user, require_home
from agentctl_core.model.types import Agent, TurnPage

SCHEMA = {
    "session_v2": set("id parent_id directory title".split()),  # noqa: SIM905
    "session_message": set("id session_id type seq time_created time_updated data".split()),  # noqa: SIM905
    "session_part": set("message_id session_id ordinal type time_updated data".split()),  # noqa: SIM905
}
CURSOR = re.compile(r"q(-?\d+)@([0-9a-f]{6})\.(\d+)")
BEFORE = re.compile(r"q(-?\d+)")
CHILDREN, CHILD_AGE_S, CHILD_QUIET_S = 20, 6 * 3600, 90
Row = sqlite3.Row


def db_path(settings: Mapping[str, Any]) -> Path:
    try:
        if configured := settings.get("db"):
            return Path(expand_user(str(configured)))
        data = os.environ.get("XDG_DATA_HOME") or require_home() / ".local" / "share"
    except NoHome as error:
        raise HarnessError(str(error)) from None
    return Path(data) / "opencode" / "opencode.db"


def connect(path: str | Path) -> sqlite3.Connection:
    try:
        uri = f"{Path(path).resolve().as_uri()}?mode=ro"
        db = sqlite3.connect(uri, uri=True, timeout=1.0)
        db.row_factory = Row
        for table, columns in SCHEMA.items():
            found = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            if not columns <= found:
                db.close()
                raise HarnessError(f"opencode's database has an unknown schema ({table})")
    except sqlite3.Error as error:
        raise HarnessError(f"opencode's database cannot be read: {error}") from None
    return db


@contextlib.contextmanager
def _open(rec: Agent) -> Iterator[sqlite3.Connection]:
    """One read transaction on a database that holds the record's session."""
    settings = config.load(Paths.from_env()).section("harness.opencode")
    with contextlib.closing(connect(db_path(settings))) as db:
        db.execute("BEGIN")
        known = db.execute("SELECT 1 FROM session_v2 WHERE id = ?", (rec.session_id,))
        if known.fetchone() is None:
            raise HarnessError("the session is not in opencode's database")
        yield db


def _data(row: Row) -> dict[str, Any]:
    try:
        value = json.loads(row["data"])
    except (ValueError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


Part = tuple[str, dict[str, Any], int, str]  # type, data, time_updated, call id


def _contents(db: sqlite3.Connection, row: Row) -> list[Part]:
    """The parts of a message: inline in its data when there are any (most messages), else its
    session_part rows. No message has both."""
    inline = _data(row).get("content")
    if isinstance(inline, list) and inline:
        when = row["time_updated"] or 0
        return [(str(p.get("type")), p, when, "") for p in inline if isinstance(p, dict)]
    query = "SELECT * FROM session_part WHERE message_id = ? ORDER BY ordinal"
    rows = db.execute(query, (row["id"],)).fetchall()
    call = lambda p: str(p["call_id"] or "") if "call_id" in p.keys() else ""  # noqa: E731, SIM118
    return [(p["type"], _data(p), p["time_updated"] or 0, call(p)) for p in rows]


def _model(data: Mapping[str, Any]) -> str:
    model = jsonl.table(data.get("model"))
    provider, ident = model.get("providerID"), model.get("id")
    return f"{provider}/{ident}" if provider and ident else ""


def _tool(db: sqlite3.Connection, rec: Agent, data: dict[str, Any], call: str) -> Any:
    from agentctl_core.harness import tools

    state = jsonl.table(data.get("state"))
    ident = data.get("id") or call
    tool = tools.tool(ident, data.get("name"), jsonl.table(state.get("input")))
    status = state.get("status")
    if status == "error":
        tool.text, tool.is_error = str(jsonl.table(state.get("error")).get("message") or ""), True
    elif status == "completed":
        content = state.get("content")
        blocks = content if isinstance(content, list) else []
        tool.text = "\n".join(str(b["text"]) for b in blocks if jsonl.table(b).get("text"))
    child = jsonl.table(state.get("metadata")).get("sessionID")
    if data.get("name") == "subagent" and isinstance(child, str):
        query = "SELECT 1 FROM session_v2 WHERE id = ? AND parent_id = ?"
        if db.execute(query, (child, rec.session_id)).fetchone():
            title = str(jsonl.table(state.get("input")).get("description") or "")
            tool.subagent = {"ref": f"{rec.host}/opencode-sub-{child}", "title": title}
    return tool


def _event(kind: str, data: dict[str, Any]) -> tuple[str, str | None] | None:
    """(text, marker) of a message that is not somebody talking; None shows nothing."""
    from agentctl_core.harness import screen

    if kind == "synthetic" or (
        kind == "system" and jsonl.table(data.get("metadata")).get("notice")
    ):
        return str(data.get("text") or jsonl.table(data.get("metadata")).get("notice")), None
    if kind == "idle" and data.get("outcome") == "failed":
        message = str(jsonl.table(data.get("error")).get("message") or "")
        limited = re.search(screen.LIMITED["opencode"], message, re.I)
        return message, "limit" if limited else "api_error"
    if kind == "idle" and data.get("outcome") == "interrupted":
        return "interrupted", "interrupted"
    if kind == "compaction":
        return str(data.get("summary") or ""), "compact"
    if kind == "agent-switched":
        return f"agent: {data.get('agent')}", None
    return None


def _draft(db: sqlite3.Connection, rec: Agent, row: Row) -> tuple[Any, int]:
    """(the message's turn or None, when any of its rows last changed)."""
    from agentctl_core.harness import tools, turns

    kind, data, seq = row["type"], _data(row), row["seq"]
    updated = row["time_updated"] or 0
    fields: dict[str, Any] = {"role": "user", "text": str(data.get("text") or "")}
    if kind == "assistant":
        said: dict[str, list[str]] = {"text": [], "reasoning": []}
        tools = []
        for kind_, body, when, call in _contents(db, row):
            updated = max(updated, when)
            if kind_ in said:
                said[kind_].append(str(body.get("text") or ""))
            elif kind_ == "tool":
                tools.append(_tool(db, rec, body, call))
        meta: dict[str, Any] = {"model": _model(data)} if _model(data) else {}
        if jsonl.table(data.get("tokens")).get("output") is not None:
            meta["tokens_out"] = data["tokens"]["output"]
        fields = {"role": "assistant", "text": "\n\n".join(filter(None, said["text"]))}
        fields |= {"thinking": "\n\n".join(filter(None, said["reasoning"]))}
        fields |= {"tools": tools, "meta": meta}
    elif kind != "user":
        event = _event(kind, data)
        if event is None:
            return None, updated
        fields = {"role": "event", "text": event[0], "marker": event[1]}
    ident, ts = f"o:{row['id']}", turns.iso(row["time_created"])
    draft = turns.Draft(id=ident, ts=ts, start=seq, end=seq + 1, touched=seq + 1, **fields)
    return draft, updated


def _messages(db: sqlite3.Connection, rec: Agent, where: str, args: tuple, limit: int) -> list[Row]:
    """`limit` messages of the session; `where` ends with the ORDER BY."""
    query = f"SELECT * FROM session_message m WHERE session_id = ? AND {where} LIMIT ?"  # noqa: S608
    return db.execute(query, (rec.session_id, *args, limit)).fetchall()


def _changed(db: sqlite3.Connection, rec: Agent, seq: int, updated: int, limit: int) -> list[Row]:
    """Assistant messages of the open turn already sent, of which a row changed since."""
    where = (
        "type = 'assistant' AND seq <= ? AND seq > COALESCE((SELECT MAX(seq) FROM session_message "
        "WHERE session_id = ? AND type = 'user' AND seq <= ?), -1) AND (time_updated > ? OR "
        "EXISTS (SELECT 1 FROM session_part p WHERE p.message_id = m.id AND p.time_updated > ?)) "
        "ORDER BY seq DESC"
    )
    args = (seq, rec.session_id, seq, updated, updated)
    return _messages(db, rec, where, args, limit)[::-1]


def _around(
    db: sqlite3.Connection, rec: Agent, turn_id: str, limit: int
) -> tuple[list[Row], bool, bool]:
    """(messages around one, whether older exist, whether newer exist)."""
    target = _messages(db, rec, "id = ? ORDER BY seq", (turn_id.removeprefix("o:"),), 1)
    if not target:
        raise NotFound("turn not found")
    seq = target[0]["seq"]
    older = _messages(db, rec, "seq < ? ORDER BY seq DESC", (seq,), limit // 2)[::-1]
    room = limit - len(older)
    rest = _messages(db, rec, "seq >= ? ORDER BY seq", (seq,), room + 1)
    rows = older + rest[:room]
    truncated = bool(_messages(db, rec, "seq < ? ORDER BY seq", (rows[0]["seq"],), 1))
    return rows, truncated, len(rest) > room


def _read(
    db: sqlite3.Connection, rec: Agent, limit: int, at: Mapping[str, str | None]
) -> tuple[Any, str | None]:
    """(the raw page, the since cursor it answers or None). `at`: cursor, before, around."""
    from agentctl_core.harness import turns

    tag = hashlib.sha1(str(rec.session_id).encode()).hexdigest()[:6]  # noqa: S324
    newest = _messages(db, rec, "1 ORDER BY seq DESC", (), 1)
    top = newest[0]["seq"] if newest else -1
    cursor, before = at.get("cursor"), at.get("before")
    match = CURSOR.fullmatch(cursor or "") if before is None else None
    last, updated, since, reset = None, 0, None, False
    truncated = more = False
    if at.get("around") is not None:
        rows, truncated, more = _around(db, rec, str(at["around"]), limit)
    elif match and match[2] == tag and int(match[1]) <= top:
        since, seen, updated = cursor, int(match[1]), int(match[3])
        new = _messages(db, rec, "seq > ? ORDER BY seq", (seen,), limit + 1)
        more, new = len(new) > limit, new[:limit]
        rows = _changed(db, rec, seen, updated, limit) + new
        last = new[-1]["seq"] if new else seen
    else:
        reset = bool(cursor) and before is None
        older_than = BEFORE.fullmatch(before or "")
        end = int(older_than[1]) if older_than else top + 1
        rows = _messages(db, rec, "seq < ? ORDER BY seq DESC", (end,), limit + 1)
        truncated, rows = len(rows) > limit, rows[:limit][::-1]
    if last is None:
        last = rows[-1]["seq"] if rows else top
    drafts = []
    for row in rows:
        draft, changed = _draft(db, rec, row)
        updated = max(updated, changed)
        if draft is not None:
            drafts.append(draft)
    for draft in drafts:
        draft.meta["cursor_start"] = f"q{draft.start}"
        draft.meta["cursor_end"] = f"q{draft.start}@{tag}.{updated}"
    first = f"q{rows[0]['seq']}" if rows else ""
    raw = turns.RawPage(drafts, f"q{last}@{tag}.{updated}", first, truncated, more=more)
    raw.reset = reset
    return raw, since


def page(
    rec: Agent,
    cursor: str | None,
    limit: int,
    before: str | None = None,
    around: str | None = None,
) -> TurnPage:
    from agentctl_core.harness import turns

    try:
        with _open(rec) as db:
            at = {"cursor": cursor, "before": before, "around": around}
            raw, since = _read(db, rec, turns.clamp(limit), at)
    except (sqlite3.Error, HarnessError, OSError):
        if rec.state == "dead" or rec.tmux is None:
            raise NotFound("the conversation cannot be read") from None
        return turns.screen_page(rec, cursor, before=before)
    live = around is None or not raw.more
    return turns.respond(rec, raw, since=since, before=before, live_turns=live)


def tool_output(rec: Agent, ref: str) -> dict[str, Any]:
    from agentctl_core.harness import tools

    turn, _, wanted = str(ref).partition("/")
    try:
        with _open(rec) as db:
            where = "id = ? ORDER BY seq"
            for message in _messages(db, rec, where, (turn.removeprefix("o:"),), 1):
                for kind, body, _, call in _contents(db, message):
                    if kind != "tool":
                        continue
                    tool = _tool(db, rec, body, call)
                    if tool.id != wanted or tool.text is None:
                        continue
                    return tools.full_output(tool)
    except (sqlite3.Error, HarnessError, OSError):
        pass
    raise NotFound("tool output not found")


def _said(db: sqlite3.Connection, row: Row) -> str:
    if row["type"] != "assistant":
        return str(_data(row).get("text") or "")
    parts = _contents(db, row)
    return "\n\n".join(str(body.get("text") or "") for kind, body, *_ in parts if kind == "text")


def _stamp(milliseconds: Any) -> str:
    return clock.iso(milliseconds / 1000) if milliseconds else ""


def _child(db: sqlite3.Connection, row: Row, now: float) -> SubInfo:
    query = "SELECT * FROM session_message WHERE session_id = ? "
    newest = db.execute(query + "ORDER BY seq DESC LIMIT 20", (row["id"],)).fetchall()
    first = db.execute(query + "AND type = 'user' ORDER BY seq LIMIT 1", (row["id"],)).fetchone()
    reply = next((m for m in newest if m["type"] == "assistant"), None)
    asked = max((m["seq"] for m in newest if m["type"] in ("user", "synthetic")), default=-1)
    updated = max([row["time_updated"] or 0, *(m["time_updated"] or 0 for m in newest)])
    state = "working" if now - updated / 1000 < CHILD_QUIET_S else "done"
    attention, data = "", _data(reply) if reply is not None else {}
    if newest and newest[0]["type"] == "idle" and _data(newest[0]).get("outcome") == "failed":
        message = jsonl.table(_data(newest[0]).get("error")).get("message")
        state, attention = "error", text.one_line(redact.text(str(message or "failed")), 500)
    elif reply is not None and reply["seq"] > asked:
        states = [
            jsonl.table(body.get("state")) for k, body, *_ in _contents(db, reply) if k == "tool"
        ]
        running = any(s.get("status") not in ("completed", "error") for s in states)
        # "tool-calls" ends a step, not the turn
        if data.get("finish") not in (None, "", "tool-calls") and not running:
            state = "done"
    return SubInfo(
        id=row["id"],
        state=state,
        title=text.one_line(redact.text(row["title"] or ""), 80),
        prompt=redact.text(_said(db, first))[:500] if first is not None else "",
        last_output=redact.text(_said(db, reply))[:800] if reply is not None else "",
        model=_model(data) or None,
        session_id=row["id"],
        started_at=_stamp(row["time_created"]),
        last_event_at=_stamp(updated),
        attention=attention,
    )


def children(rec: Agent, now: float) -> tuple[SubInfo, ...]:
    """The newest child sessions; never raises."""
    found: list[SubInfo] = []
    try:
        with _open(rec) as db:
            query = (
                "SELECT id, title, time_created, time_updated FROM session_v2 "
                "WHERE parent_id = ? AND time_updated >= ? ORDER BY time_updated DESC LIMIT ?"
            )
            since = int((now - CHILD_AGE_S) * 1000)
            for row in db.execute(query, (rec.session_id, since, CHILDREN)).fetchall():
                if re.fullmatch(r"[A-Za-z0-9_-]{1,48}", str(row["id"])):
                    with contextlib.suppress(Exception):
                        found.append(_child(db, row, now))
    except Exception:  # an unreadable database never breaks a sweep
        return ()
    return tuple(found)
