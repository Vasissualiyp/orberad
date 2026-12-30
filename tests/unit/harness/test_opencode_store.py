"""The database reader over a synthetic database of the same tables."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from agentctl_core.harness.opencode import HARNESS, store
from agentctl_core.kernel.errors import HarnessError, NotFound
from agentctl_core.model.types import Agent, TmuxLoc

SID, CHILD = "ses_0000demo", "ses_0000child"
NOW = 1_900_000_000
MS = NOW * 1000
TABLES = """
CREATE TABLE session_v2 (id TEXT, parent_id TEXT, directory TEXT, title TEXT,
  time_created INTEGER, time_updated INTEGER);
CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, seq INTEGER,
  time_created INTEGER, time_updated INTEGER, data TEXT);
CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT,
  call_id TEXT, time_updated INTEGER, data TEXT);
"""


class Database:
    def __init__(self, path: Path) -> None:
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.executescript(TABLES)
        self.seq = 0
        self.session(SID)

    def session(self, sid: str, parent: str | None = None, at: int = MS) -> None:
        row = (sid, parent, "/home/alice/src/demo-project", f"title of {sid}", at, at)
        self.db.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?)", row)

    def message(self, mid: str, kind: str, data: dict, sid: str = SID, at: int = MS) -> None:
        self.seq += 1
        row = (mid, sid, kind, self.seq, at, at, json.dumps(data))
        self.db.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)", row)

    def part(self, mid: str, ordinal: int, kind: str, data: dict, at: int = MS) -> None:
        row = (mid, SID, ordinal, kind, f"call_{mid}{ordinal}", at, json.dumps(data))
        self.db.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?)", row)


def rec(**changes) -> Agent:
    values = {"key": "opencode-0123456789ab", "host": "box1", "kind": "opencode"}
    return Agent(**{**values, "session_id": SID, "state": "idle", **changes})


@pytest.fixture
def path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    (tmp_path / "data" / "opencode").mkdir(parents=True)
    return tmp_path / "data" / "opencode" / "opencode.db"


@pytest.fixture
def db(path: Path) -> Database:
    return Database(path)


def test_path(path: Path) -> None:
    assert store.db_path({}) == path
    assert store.db_path({"db": "/srv/x.db"}) == Path("/srv/x.db")


def test_opened_read_only(db: Database, path: Path) -> None:
    connection = store.connect(path)
    with pytest.raises(sqlite3.OperationalError):
        connection.execute("DELETE FROM session_v2")
    connection.close()


def test_unknown_schema(tmp_path: Path) -> None:
    other = tmp_path / "other.db"
    sqlite3.connect(other).execute("CREATE TABLE session_v2 (id TEXT)").connection.close()
    for bad in (other, tmp_path / "absent.db"):
        with pytest.raises(HarnessError):
            store.connect(bad)


def assistant(db: Database, mid: str = "m2") -> None:
    model = {"providerID": "provider", "id": "model"}
    db.message(mid, "assistant", {"model": model, "tokens": {"output": 7}})
    db.part(mid, 0, "reasoning", {"text": "thinking"})
    db.part(mid, 1, "text", {"text": "Running it."})
    done = {"status": "completed", "input": {"command": "ls"}}
    done["content"] = [{"type": "text", "text": "a\nb"}]
    db.part(mid, 2, "tool", {"id": "call_1", "name": "shell", "state": done})
    failed = {"status": "error", "input": {}, "error": {"message": "nope"}}
    db.part(mid, 3, "tool", {"id": "call_2", "name": "read", "state": failed})
    running = {"status": "running", "input": {"description": "Reply pong"}}
    running["metadata"] = {"sessionID": CHILD}
    db.part(mid, 4, "tool", {"id": "call_3", "name": "subagent", "state": running})


def inline(db: Database, mid: str = "m2", at: int = MS) -> None:
    """The same message as `assistant`, with its parts inline in its data (most real messages)."""
    done = {"status": "completed", "input": {"command": "ls"}}
    done["content"] = [{"type": "text", "text": "a\nb"}]
    content = [
        {"type": "reasoning", "text": "thinking"},
        {"type": "text", "text": "Running it."},
        {"type": "tool", "id": "call_1", "name": "shell", "state": done},
        {"type": "tool", "id": "call_2", "name": "read", "state": {"status": "running"}},
    ]
    model = {"providerID": "provider", "id": "model"}
    data = {"model": model, "tokens": {"output": 7}, "content": content}
    db.message(mid, "assistant", data, at=at)


def test_inline_parts_and_part_rows_read_alike(db: Database) -> None:
    db.message("m1", "user", {"text": "go"})
    inline(db, "m2")
    assistant(db, "m3")  # parts in session_part, "content" absent
    db.message("m4", "assistant", {"content": []})  # an empty list means: the rows
    db.part("m4", 0, "text", {"text": "from a row"})
    turns = {t.id: t for t in HARNESS.transcript(rec()).turns}
    one, two = turns["o:m2"], turns["o:m3"]
    assert (one.text, one.thinking) == (two.text, two.thinking) == ("Running it.", "thinking")
    assert one.tools[0].summary == two.tools[0].summary == "$ ls"
    assert one.tools[0].output.head == "a\nb" and one.tools[1].output is None
    assert turns["o:m4"].text == "from a row"
    assert HARNESS.tool_output(rec(), "o:m2/call_1")["text"] == "a\nb"


def test_an_open_inline_turn_is_sent_again_when_it_changed(db: Database) -> None:
    db.message("m1", "user", {"text": "go"})
    inline(db, "m2")
    first = HARNESS.transcript(rec())
    assert HARNESS.transcript(rec(), first.cursor).turns == ()
    done = {"status": "completed", "input": {}, "content": [{"type": "text", "text": "ok"}]}
    row = db.db.execute("SELECT data FROM session_message WHERE id = 'm2'").fetchone()
    data = json.loads(row[0])
    data["content"][3]["state"] = done
    update = "UPDATE session_message SET data = ?, time_updated = ? WHERE id = 'm2'"
    db.db.execute(update, (json.dumps(data), MS + 5))
    again = HARNESS.transcript(rec(), first.cursor)
    assert [t.id for t in again.turns] == ["o:m2"]
    assert again.turns[0].tools[1].output.head == "ok"
    assert HARNESS.transcript(rec(), again.cursor).turns == ()


def test_turns_of_every_type(db: Database) -> None:
    db.session(CHILD, SID)
    db.message("m1", "user", {"text": "do it"})
    assistant(db)
    db.message("m3", "synthetic", {"text": "background result"})
    db.message("m4", "system", {"text": "quiet"})
    db.message("m5", "idle", {"outcome": "failed", "error": {"message": "Model unavailable"}})
    db.message("m6", "idle", {"outcome": "failed", "error": {"message": "usage limit"}})
    db.message("m7", "idle", {"outcome": "interrupted"})
    db.message("m8", "idle", {"outcome": "succeeded"})
    db.message("m9", "compaction", {"summary": "so far"})
    db.message("m10", "agent-switched", {"agent": "plan"})
    page = HARNESS.transcript(rec())
    turns = {t.id: t for t in page.turns}
    assert list(turns) == [f"o:m{n}" for n in (1, 2, 3, 5, 6, 7, 9, 10)]
    assert (turns["o:m1"].role, turns["o:m1"].text) == ("user", "do it")
    said = turns["o:m2"]
    assert (said.role, said.text, said.thinking) == ("assistant", "Running it.", "thinking")
    assert said.meta["model"] == "provider/model" and said.meta["tokens_out"] == 7
    shell, read, sub = said.tools
    assert shell.output.head == "a\nb" and not shell.output.is_error
    assert read.output.is_error and sub.output is None
    assert sub.subagent == {"ref": f"box1/opencode-sub-{CHILD}", "title": "Reply pong"}
    assert [turns[f"o:m{n}"].marker for n in (5, 6, 7, 9)] == [
        *("api_error", "limit", "interrupted", "compact")
    ]
    assert turns["o:m10"].text == "agent: plan"
    assert HARNESS.tool_output(rec(), shell.output.full_ref)["text"] == "a\nb"
    for missing in ("o:m2/none", "o:m99/call_1", "o:m2/call_3"):
        with pytest.raises(NotFound):
            HARNESS.tool_output(rec(), missing)


def test_cursors(db: Database) -> None:
    for number in range(1, 7):
        db.message(f"m{number}", "user", {"text": str(number)})
    newest = HARNESS.transcript(rec(), limit=2)
    assert [t.id for t in newest.turns] == ["o:m5", "o:m6"] and newest.truncated_before
    older = HARNESS.transcript(rec(), limit=10, before=newest.first)
    assert [t.id for t in older.turns] == ["o:m1", "o:m2", "o:m3", "o:m4"]
    assert not older.truncated_before
    assert HARNESS.transcript(rec(), newest.cursor).turns == ()
    db.message("m7", "user", {"text": "7"})
    db.message("m8", "user", {"text": "8"})
    since = HARNESS.transcript(rec(), newest.cursor, limit=1)
    assert [t.id for t in since.turns] == ["o:m7"] and since.more
    assert [t.id for t in HARNESS.transcript(rec(), since.cursor).turns] == ["o:m8"]
    for stale in ("q99@000000.0", "b12@abc", since.cursor.replace("q7@", "q99@")):
        page = HARNESS.transcript(rec(), stale)
        assert page.reset and len(page.turns) == 8
    around = HARNESS.transcript(rec(), limit=4, around="o:m3")
    assert [t.id for t in around.turns] == ["o:m1", "o:m2", "o:m3", "o:m4"] and around.more
    with pytest.raises(NotFound):
        HARNESS.transcript(rec(), around="o:m99")


def test_open_turn_is_sent_again_when_a_part_changed(db: Database) -> None:
    db.message("m1", "user", {"text": "go"})
    assistant(db)
    first = HARNESS.transcript(rec())
    assert HARNESS.transcript(rec(), first.cursor).turns == ()
    db.db.execute("UPDATE session_part SET time_updated = ? WHERE ordinal = 4", (MS + 5,))
    db.message("m3", "assistant", {}, at=MS + 5)
    again = HARNESS.transcript(rec(), first.cursor)
    assert [t.id for t in again.turns] == ["o:m2", "o:m3"]
    assert HARNESS.transcript(rec(), again.cursor).turns == ()


def test_fallback(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    from agentctl_core.harness import turns

    monkeypatch.setattr(turns, "screen_page", lambda rec, cursor, before=None: "screen")
    live = rec(session_id="ses_0000else", tmux=TmuxLoc(socket="/x", pane_id="%1"))
    assert HARNESS.transcript(live) == "screen"
    with pytest.raises(NotFound):
        HARNESS.transcript(rec(session_id="ses_0000else"))


def test_children(db: Database) -> None:
    def child(sid: str, *messages: tuple[str, dict], at: int = MS) -> None:
        db.session(sid, SID, at)
        for number, (kind, data) in enumerate(messages):
            db.message(f"{sid}-{number}", kind, data, sid=sid, at=at)

    asked = ("user", {"text": "say pong"})
    model = {"providerID": "provider", "id": "model"}
    child("ses_done", asked, ("assistant", {"finish": "stop", "model": model}))
    db.part("ses_done-1", 0, "text", {"text": "pong"})
    said = {"finish": "stop", "content": [{"type": "text", "text": "inline pong"}]}
    child("ses_inline", asked, ("assistant", said))
    running = {"type": "tool", "name": "shell", "state": {"status": "running"}}
    child("ses_running", asked, ("assistant", {"finish": "stop", "content": [running]}))
    child("ses_busy", asked, ("assistant", {"finish": "tool-calls"}))
    child("ses_quiet", asked, at=MS - 100_000)
    child("ses_failed", asked, ("idle", {"outcome": "failed", "error": {"message": "boom"}}))
    child("ses_old", asked, at=MS - 7 * 3600 * 1000)
    found = {info.id: info for info in store.children(rec(), NOW)}
    states = {key: info.state for key, info in found.items()}
    assert states == {
        "ses_done": "done",
        "ses_inline": "done",
        "ses_running": "working",
        "ses_busy": "working",
        "ses_quiet": "done",
        "ses_failed": "error",
    }
    done = found["ses_done"]
    assert (done.prompt, done.last_output, done.model) == ("say pong", "pong", "provider/model")
    assert done.title == "title of ses_done" and done.session_id == "ses_done"
    assert done.started_at and done.last_event_at
    assert found["ses_failed"].attention == "boom"
    assert found["ses_inline"].last_output == "inline pong"
    assert store.children(rec(session_id=None), NOW) == ()


def test_children_of_an_unreadable_database(path: Path) -> None:
    assert store.children(rec(), NOW) == ()
