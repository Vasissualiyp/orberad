import json
import os
import sqlite3
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.kernel.errors import Refused
from agentctl_core.testing.agents import InMemoryHarness, install_harness

SID = "11111111-2222-4333-8444-555555555555"
OTHER = "22222222-2222-4333-8444-555555555555"


def write(path: Path, *rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def claude_file(tmp_path, sid=SID, text="fix the parser", cwd="/home/alice/src/demo-project"):
    user = {"type": "user", "cwd": cwd, "message": {"role": "user", "content": text}}
    return write(tmp_path / "claude" / "projects" / "p" / f"{sid}.jsonl", user)


@pytest.fixture
def homes(tmp_path, monkeypatch, env):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    return env


def opencode_db(tmp_path) -> None:
    path = Path(os.environ["XDG_DATA_HOME"]) / "opencode" / "opencode.db"
    path.parent.mkdir(parents=True)
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE session_v2(id, parent_id, directory, title, time_updated);"
        "CREATE TABLE session_message(id, session_id, type, seq, time_created, time_updated, data);"
        "CREATE TABLE session_part(message_id, session_id, ordinal, type, time_updated, data);"
        "INSERT INTO session_v2 VALUES('ses_0000demo', NULL, '/home/alice/o', 'open one', 1000);"
        "INSERT INTO session_v2 VALUES('ses_0000child', 'ses_0000demo', '/x', 'child', 1000);"
    )
    db.commit()
    db.close()


def test_rows_of_the_three_harnesses(homes, tmp_path) -> None:
    claude_file(tmp_path)
    meta = {"type": "session_meta", "payload": {"cwd": "/home/alice/c"}}
    said = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}
    day = tmp_path / "codex" / "sessions" / "2026" / "01" / "02"
    write(day / f"rollout-x-{OTHER}.jsonl", meta, {"type": "response_item", "payload": said})
    opencode_db(tmp_path)
    rows = {s.kind: s for s in agents.sessions().sessions}
    assert (rows["claude"].session_id, rows["claude"].title) == (SID, "fix the parser")
    assert (rows["codex"].session_id, rows["codex"].cwd) == (OTHER, "/home/alice/c")
    assert rows["opencode"].session_id == "ses_0000demo"
    assert [s.kind for s in agents.sessions(cwd="/home/alice/src").sessions] == ["claude"]
    assert [s.kind for s in agents.sessions(query="OPEN ONE").sessions] == ["opencode"]
    assert agents.sessions(limit=1).partial


def test_an_open_session_names_its_agent(homes, tmp_path) -> None:
    claude_file(tmp_path)
    undo = install_harness(InMemoryHarness("claude"))
    rec = homes.start(kind="claude", resume=SID)
    (row,) = agents.sessions(kind="claude").sessions
    undo()
    assert row.ref == f"box1/{rec.key}"


def test_other_machines_are_refused(homes) -> None:
    with pytest.raises(Refused):
        agents.sessions(host="box2")
