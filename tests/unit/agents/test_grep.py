import json

import pytest

from agentctl_core import agents
from agentctl_core.agents.search import search
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Turn, TurnPage

SECRET = "ghp_" + "Ab3" * 12
SID = "11111111-2222-4333-8444-555555555555"
OTHER = "22222222-2222-4333-8444-555555555555"


def write(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def claude_file(tmp_path, sid=SID, text=""):
    user = {"type": "user", "cwd": "/home/alice", "message": {"role": "user", "content": text}}
    return write(tmp_path / "claude" / "projects" / "p" / f"{sid}.jsonl", user)


@pytest.fixture
def homes(tmp_path, monkeypatch, env):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setattr("shutil.which", lambda name: None)
    return env


def test_only_prose_is_searched(homes, tmp_path) -> None:
    claude_file(tmp_path, text=f"the Quokka uses {SECRET} today")
    claude_file(tmp_path, OTHER, "<system-reminder>quokka</system-reminder>")
    context = {"type": "message", "role": "user", "content": "<environment_context>quokka"}
    day = tmp_path / "codex" / "sessions" / "2026" / "01" / "02"
    write(day / f"rollout-{SID}.jsonl", {"type": "response_item", "payload": context})
    (hit,) = agents.grep("quokka")
    assert (hit["kind"], hit["session_id"], hit["role"]) == ("claude", SID, "user")
    assert "Quokka" in hit["snippet"] and SECRET not in hit["snippet"]
    assert agents.grep(SECRET[:12]) == ()
    assert agents.grep(r"qu.kka\s+uses", regex=True)
    assert agents.grep("quokka", kind="codex") == ()
    with pytest.raises(Refused):
        agents.grep("(", regex=True)
    with pytest.raises(Refused):
        agents.grep("x" * 201)


def test_ripgrep_only_narrows(homes, tmp_path, monkeypatch) -> None:
    first = claude_file(tmp_path, text="a needle")
    claude_file(tmp_path, OTHER, "a needle too")
    stub = tmp_path / "bin" / "rg"
    stub.parent.mkdir()
    stub.write_text(f"#!/bin/sh\necho '{first}'\n")
    stub.chmod(0o755)
    monkeypatch.setattr("shutil.which", lambda name: str(stub))
    monkeypatch.setenv("PATH", f"{stub.parent}:/usr/bin:/bin")
    assert [h["session_id"] for h in agents.grep("needle")] == [SID]
    stub.write_text("#!/bin/sh\nexit 2\n")  # a failure reads every file
    assert len(agents.grep("needle")) == 2


def test_search_over_agents(homes) -> None:
    rec, other = homes.start(), homes.start()
    turns = (
        Turn("t1", seq=1, ts="2026-01-01T00:00:00Z", role="user", text="find the Xylophone"),
        Turn("t2", seq=2, ts="2026-01-02T00:00:00Z", role="event", text="xylophone event"),
        Turn("t3", seq=3, ts="2026-01-03T00:00:00Z", role="assistant", text=f"key {SECRET}"),
    )

    def transcript(record, cursor=None, limit=40, *, before=None):
        return TurnPage(turns if record.key == rec.key else (), cursor="c")

    homes.harness.transcript = transcript
    found = search("xylophone missing a")
    (hit,) = found.hits
    assert (hit.turn, hit.words, found.partial) == ("t1", ("xylophone",), False)
    assert search("xylophone", refs=[other.key]).hits == ()
    assert search(SECRET[:12]).hits == ()
    with pytest.raises(Refused):
        search("a b")


def test_a_turn_of_several_rows_is_one_hit(homes, tmp_path) -> None:
    rows = [
        {"type": "user", "message": {"role": "user", "content": "start"}},
        *(
            {"type": "assistant", "message": {"role": "assistant", "id": "m1",
             "content": [{"type": "text", "text": word}]}}
            for word in ("first wombat", "second wombat")
        ),
    ]  # fmt: skip
    write(tmp_path / "claude" / "projects" / "p" / f"{SID}.jsonl", *rows)
    hits = agents.grep("wombat")
    assert len(hits) == 1 and hits[0]["role"] == "assistant"  # one turn, one hit


def opencode_db(rows) -> None:
    import os
    import sqlite3
    from pathlib import Path

    path = Path(os.environ["XDG_DATA_HOME"]) / "opencode" / "opencode.db"
    path.parent.mkdir(parents=True)
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE session_v2(id, parent_id, directory, title, time_updated);"
        "CREATE TABLE session_message(id, session_id, type, seq, time_created, time_updated, data);"
        "CREATE TABLE session_part(message_id, session_id, ordinal, type, time_updated, data);"
    )
    for table, values in rows:
        marks = ",".join("?" * len(values))
        db.execute(f"INSERT INTO {table} VALUES({marks})", values)
    db.commit()
    db.close()


def test_opencode_inline_and_separate_parts_redacted_first(homes) -> None:
    import time as clock

    now = int(clock.time() * 1000)
    inline = {"content": [{"type": "text", "text": f"the numbat key is {SECRET}"}]}
    user = {"text": "where is the numbat"}
    opencode_db(
        [
            ("session_v2", ("ses_0000demo", None, "/home/alice/o", "demo", now)),
            ("session_message", ("m1", "ses_0000demo", "user", 1, now, now, json.dumps(user))),
            ("session_message", ("m2", "ses_0000demo", "assistant", 2, now + 1, now,
                                 json.dumps(inline))),
            ("session_message", ("m3", "ses_0000demo", "assistant", 3, now + 2, now,
                                 json.dumps({"content": []}))),
            ("session_part", ("m3", "ses_0000demo", 0, "text", now,
                              json.dumps({"type": "text", "text": "a numbat in a part"}))),
        ]
    )  # fmt: skip
    hits = agents.grep("numbat", kind="opencode")
    assert sorted(h["role"] for h in hits) == ["assistant", "assistant", "user"]
    assert all(h["session_id"] == "ses_0000demo" for h in hits)
    assert any("in a part" in h["snippet"] for h in hits)
    assert not any(SECRET in h["snippet"] for h in hits)
    assert agents.grep(SECRET[:12], kind="opencode") == ()  # hidden text confirms nothing
