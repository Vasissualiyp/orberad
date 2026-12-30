"""The round-2 commands through `cli.main.run`. Operations of other modules are replaced by
recorders, so what is tested is the arguments they get and what is printed."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentctl_core import agents
from agentctl_core.agents import rails, records
from agentctl_core.agents.results import BootResult, RunResult, WaitResult
from agentctl_core.auth.contrib import Auth
from agentctl_core.cli import main
from agentctl_core.cli.contrib import COMMANDS, Commands
from agentctl_core.cli.symbols import SYMBOLS
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.card import card_of
from agentctl_core.model.types import (
    WORDS,
    Brief,
    DeleteResult,
    HandoffPreview,
    ModelInfo,
    Option,
    OutboxFile,
    Patch,
    Permission,
    Question,
    QuestionPart,
    SearchHit,
    SearchResult,
    Session,
    SessionList,
    StartSpec,
    Turn,
    TurnPage,
    Upload,
)
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    harness = InMemoryHarness()
    ctx = make_context(tmp_path, tmux=FakeTmux(), clock=FakeClock())
    restore_context = records.use(ctx)
    restore_harness = install_harness(harness)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    config = Config({"agents": {"default_kind": "memory"}})
    booted = boot([CorePoints(), Harnesses(), Auth(), Commands()], paths=ctx.paths, config=config)
    rec = agents.start(StartSpec(kind="memory", cwd=str(tmp_path), actor=rails.cli_actor()))
    calls: list[tuple] = []

    def fake(name: str, result: Any = None) -> None:
        def call(*args: Any, **kwargs: Any) -> Any:
            calls.append((name, args, kwargs))
            if isinstance(result, Exception):
                raise result
            return result

        monkeypatch.setattr(agents, name, call)

    def run(*argv: str, out: Any = None) -> SimpleNamespace:
        out, err = out or io.StringIO(), io.StringIO()
        monkeypatch.setattr(sys, "stderr", err)
        status = main.run(list(argv), booted, out, err)
        text = out.getvalue() if isinstance(out, io.StringIO) else ""
        return SimpleNamespace(status=status, out=text, err=err.getvalue())

    def stdin(text: str) -> None:
        monkeypatch.setattr(sys, "stdin", Terminal(text))

    yield SimpleNamespace(
        ctx=ctx, harness=harness, rec=rec, key=rec.key, calls=calls, fake=fake, run=run,
        stdin=stdin, tmp=tmp_path, monkeypatch=monkeypatch,
    )  # fmt: skip
    restore_harness()
    restore_context()


def data(done: SimpleNamespace) -> dict:
    assert done.status == 0, done.err
    return json.loads(done.out)


def failed(done: SimpleNamespace, status: int, code: str) -> None:
    assert done.status == status, done.err
    assert json.loads(done.err.splitlines()[-1])["code"] == code


def ask_permission(env: SimpleNamespace) -> None:
    permission = Permission(text="Bash: ls", options=(Option(1, "Yes"), Option(2, "No")))
    fields = {"permission": permission}
    env.ctx.store.set_state(env.key, "needs_permission", source="hook", event="x", fields=fields)


def test_every_command_loads(env: SimpleNamespace) -> None:
    for name, _ in COMMANDS:
        if name != "hook":
            assert env.run(name, "--help").status == 0, name


def test_answer_with_options_and_interactively(env: SimpleNamespace) -> None:
    ask_permission(env)
    done = env.run("answer", env.key, "--choice", "1", "--label", "Yes")
    assert done.status == 0 and "Bash: ls" in done.out and "answered" in done.out
    assert env.harness.answers[-1][1].choice == "1"
    ask_permission(env)
    env.stdin("2\n")
    assert data(env.run("answer", env.key, "--json"))["answered"] is True
    assert env.harness.answers[-1][1].label == "No"


def test_answer_prints_the_descriptions_of_the_options(env: SimpleNamespace) -> None:
    options = (Option(1, "Yes", description="Only this time"), Option(2, "No"))
    fields = {"permission": Permission(text="Bash: ls", options=options)}
    env.ctx.store.set_state(env.key, "needs_permission", source="hook", event="x", fields=fields)
    done = env.run("answer", env.key, "--choice", "1", "--label", "Yes")
    assert "  1. Yes\n     Only this time\n  2. No\n" in done.out


def test_answer_reads_the_screen_when_the_options_are_not_known(env: SimpleNamespace) -> None:
    """No server swept since the permission hook: the command looks at the screen itself."""
    options = (Option(1, "Yes"), Option(2, "No"))
    seen = Patch("scrape", fields={"permission": Permission(text="Bash: ls", options=options)})
    env.monkeypatch.setattr(env.harness, "caps", env.harness.caps | {"scrape"})
    env.monkeypatch.setattr(env.harness, "scrape", lambda pane, rec: seen)
    fields = {"permission": Permission(text="Bash: ls")}
    env.ctx.store.set_state(env.key, "needs_permission", source="hook", event="x", fields=fields)
    env.stdin("2\n")
    done = env.run("answer", env.key)
    assert done.status == 0, done.err
    assert env.harness.answers[-1][1].label == "No" and "  2. No" in done.out


def test_answer_a_question_by_flags_and_by_typing(env: SimpleNamespace) -> None:
    part = QuestionPart(key="q0", text="Which?", options=(Option(1, "A"), Option(2, "B")))
    fields = {"question": Question(kind="fake", parts=(part,))}

    def ask() -> None:
        env.ctx.store.set_state(env.key, "waiting_input", source="hook", event="x", fields=fields)

    ask()
    assert env.run("answer", env.key, "--part", "q0=A").status == 0
    assert env.harness.answers[-1][1].parts == ({"key": "q0", "values": ["A"]},)
    ask()
    assert env.run("answer", env.key, "--text", "q0=other").status == 0
    assert env.harness.answers[-1][1].parts[0]["text"] == "other"
    ask()
    env.stdin("2\n")
    assert env.run("answer", env.key).status == 0
    assert env.harness.answers[-1][1].parts == ({"key": "q0", "values": ["B"]},)


def test_answer_refusals(env: SimpleNamespace) -> None:
    failed(env.run("answer", env.key, "--json"), 5, "stale")
    ask_permission(env)
    failed(env.run("answer", env.key, "--json"), 2, "bad_request")  # no terminal
    failed(env.run("answer", env.key, "--part", "x", "--json"), 2, "bad_request")
    env.monkeypatch.setenv("ACTL_AGENT", "memory-other")
    failed(env.run("answer", env.key, "--choice", "1", "--label", "Yes", "--json"), 3,
           "inside_agent")  # fmt: skip
    assert env.harness.answers == []


def test_continue_and_wait(env: SimpleNamespace) -> None:
    env.fake("continue_", ["box1/a"])
    assert data(env.run("continue", "--kind", "claude", "--json")) == {"continued": ["box1/a"]}
    assert env.calls[-1][2]["kind"] == "claude"
    assert env.run("continue").out == "continued box1/a\n"
    card = card_of(env.rec)
    env.fake("wait", WaitResult(done=(card,)))
    done = env.run("wait", env.key, "--any", "--state", "done,idle", "--timeout", "3")
    assert done.status == 0 and done.out.startswith("finished ")
    assert env.calls[-1][2] == {"states": ("done", "idle"), "timeout": 3.0, "any_": True}
    env.fake("wait", WaitResult(pending=(card,), timed_out=True))
    done = env.run("wait", env.key, "--json")
    failed(done, 1, "timeout")
    assert json.loads(done.out)["timed_out"] is True
    failed(env.run("wait", env.key, "--state", "nope", "--json"), 2, "bad_request")


def test_run_succeeds_only_when_done_or_idle(env: SimpleNamespace) -> None:
    card = card_of(env.rec)
    env.fake("run", RunResult(card, "done", "the reply"))
    done = env.run("run", "-o", "out.txt", "--kill", "hi")
    assert done.status == 0 and done.out == "the reply\n"
    spec = env.calls[-1][1][0]
    assert (spec.kind, spec.prompt) == ("memory", "hi")
    assert env.calls[-1][2]["out"] == str(env.tmp / "out.txt") and env.calls[-1][2]["kill"]
    env.fake("run", RunResult(card, "needs_permission"))
    done = env.run("run", "hi", "--json")
    failed(done, 1, "not_done")
    assert json.loads(done.out)["state"] == "needs_permission"


def test_attach(env: SimpleNamespace) -> None:
    env.fake("attach_command", ["tmux", "attach", "-t", "a b"])
    assert env.run("attach", env.key, "--print").out == "tmux attach -t 'a b'\n"
    assert data(env.run("attach", env.key, "--json"))["argv"][0] == "tmux"
    executed: list = []
    env.monkeypatch.setattr("os.execvpe", lambda *args: executed.append(args))
    assert env.run("attach", env.key, "--here").status == 0
    assert executed[0][0] == "tmux" and env.calls[-1][2] == {"here": True}


def test_user_fields(env: SimpleNamespace) -> None:
    def record() -> Any:
        return env.ctx.store.get(env.key)

    assert data(env.run("mark", env.key, "done", "--json"))["card"]["mark"] == "done"
    assert env.run("unmark", env.key).out.startswith("unmarked ")
    assert env.run("pin", env.key).status == 0 and record().pinned
    assert env.run("pin", env.key, "--off").out.startswith("unpinned ") and not record().pinned
    assert env.run("label", env.key, "the parser").status == 0 and record().label == "the parser"
    assert env.run("label", env.key).status == 0 and not record().label
    assert env.run("name", env.key, "otter").out.endswith("otter\n")
    cleared = env.run("name", env.key)
    assert cleared.out.startswith("cleared the name of ") and not record().name
    assert "otter" not in cleared.out and len(cleared.out.split()) == 5  # no derived word
    assert env.run("seen", env.key).status == 0 and record().seen_at
    assert env.run("dismiss", env.key).status == 0 and record().dismissed_since
    assert env.run("undismiss", env.key).status == 0 and not record().dismissed_since
    failed(env.run("seen", "nobody", "--json"), 4, "not_found")


def test_model_and_models(env: SimpleNamespace) -> None:
    env.fake("set_model", env.rec)
    assert data(env.run("model", env.key, "m2", "--json"))["card"]["key"] == env.key
    env.fake("model_catalogue", (ModelInfo("m1", default=True), ModelInfo("m2", denied=True)))
    assert env.run("models", "--fresh").out == "m1  default\nm2  denied\n"
    assert env.calls[-1][1:] == (("memory",), {"fresh": True})
    env.fake("set_model", Refused("denied_model", "not allowed"))
    failed(env.run("model", env.key, "m2", "--json"), 3, "denied_model")


def test_delete_asks_and_takes_several(env: SimpleNamespace) -> None:
    env.fake("delete", "box1/x")
    failed(env.run("delete", env.key, "--yes", "--json"), 3, "alive")
    env.ctx.store.set_state(env.key, "dead", source="cli", event="kill")
    failed(env.run("delete", env.key, "--json"), 2, "bad_request")
    env.stdin("n\n")
    assert env.run("delete", env.key).status == 1 and env.calls == []
    assert data(env.run("delete", env.key, "--yes", "--json")) == {"deleted": True}
    results = (
        DeleteResult("a", True, True),
        DeleteResult("b", True),
        DeleteResult("c", False, why="alive"),
    )
    env.fake("delete_dead", results)
    three = [env.key] * 3  # refs are resolved before anything is asked of their machine
    done = env.run("delete", *three, "--yes")
    assert done.out == "deleted a\nwould delete b\nkept c: alive\n"
    assert len(data(env.run("delete", *three, "--dry-run", "--json"))["results"]) == 3
    assert env.calls[-1][2]["dry_run"] is True


def test_revive(env: SimpleNamespace) -> None:
    env.fake("revive", env.rec)
    assert env.run("revive", env.key).out.startswith("revived ")
    assert env.run("revive", env.key, "--yes").out.startswith("revived ")  # as kill and delete
    assert [c[0] for c in env.calls] == ["revive", "revive"]  # never revive_boot
    failed(env.run("revive", env.key, "--dry-run", "--json"), 2, "bad_request")
    env.fake("revive_pending", ())
    assert env.run("revive").out == "nothing to revive\n"
    env.fake("revive_pending", (env.rec, env.rec))
    assert data(env.run("revive", "--dry-run", "--json"))["pending"] == 2
    env.stdin("y\n")
    assert env.run("revive").out.count("revived ") == 2
    env.fake("revive", NotFound("cwd is gone"))
    env.stdin("y\n")
    assert env.run("revive").out.count("failed box1/") == 2
    env.fake("revive_boot", BootResult(skipped="already ran"))
    assert env.run("revive", "--yes").out == "nothing done: already ran\n"
    discard = sys.modules["agentctl_core.agents.revive"]
    env.monkeypatch.setattr(discard, "discard", lambda: 3)
    assert data(env.run("revive", "--discard", "--json")) == {"discarded": 3}
    env.monkeypatch.setenv("ACTL_AGENT", "memory-other")
    failed(env.run("revive", "--yes", "--json"), 3, "inside_agent")


def test_handoff_and_duplicate(env: SimpleNamespace) -> None:
    env.fake("handoff", env.rec)
    argv = ("--to", "codex", "--note", "n", "--no-transcript", "--close", "--mark-old", "done")
    assert data(env.run("handoff", env.key, *argv, "-C", ".", "--json"))["card"]
    spec = env.calls[-1][1][1]
    assert (spec.kind, spec.note, spec.cwd) == ("codex", "n", str(env.tmp))
    assert (spec.transcript, spec.close_source, spec.mark_old) == (False, True, "done")
    preview = HandoffPreview("box1/a", ("claude",), ("box1",), {"kind": "claude"}, "the brief")
    env.fake("handoff_preview", preview)
    done = env.run("handoff", env.key, "--dry-run")
    assert "from box1/a: kind=claude" in done.out and "the brief" in done.out
    assert data(env.run("handoff", env.key, "--dry-run", "--json"))["source"] == "box1/a"
    env.fake("duplicate", env.rec)
    assert env.run("duplicate", env.key, "go", "--name", "otter").status == 0
    spec = env.calls[-1][1][1]
    assert (spec.prompt, spec.name, spec.cwd) == ("go", "otter", None)
    env.fake("handoff", Refused("subagent", "no"))
    failed(env.run("handoff", env.key, "--json"), 3, "subagent")


def test_transcript_and_brief(env: SimpleNamespace) -> None:
    turn = Turn(id="t1", role="user", text="hello\x1b[31m")
    page = TurnPage((turn,), cursor="c1")
    env.harness.transcript = lambda rec, cursor=None, limit=40, *, before=None: page
    assert env.run("transcript", env.key).out == "user\nhello\n\n"
    assert data(env.run("transcript", env.key, "-n", "5", "--json"))["cursor"] == "c1"
    failed(env.run("transcript", env.key, "--around", "t1", "--json"), 3, "unsupported")
    failed(env.run("transcript", env.key, "--tool", "t1/x", "--json"), 3, "unsupported")
    env.harness.caps = env.harness.caps | {"tool_output"}
    env.harness.tool_output = lambda rec, ref: {"text": "out", "bytes": 3, "truncated": False}
    assert env.run("transcript", env.key, "--tool", "t1/x").out == "out\n"
    blocked = {"type": "limit", "text": "wait"}
    brief = Brief("box1/a", "done", "done", "t0", task="fix", blocked_on=blocked)
    env.fake("brief", brief)
    assert "task: fix\nblocked on: wait" in env.run("brief", env.key).out
    assert data(env.run("brief", env.key, "--json"))["ref"] == "box1/a"


def test_search_grep_recent(env: SimpleNamespace) -> None:
    env.fake("search", SearchResult((SearchHit("box1/a", "t1", "a snippet"),), partial=True))
    done = env.run("search", "two", "words", "-k", "memory")
    assert done.out.startswith("box1/a  t1  a snippet\n(not everything")
    assert env.calls[-1][1] == ("two words",)
    assert env.calls[-1][2]["refs"] == [f"box1/{env.key}"]
    env.fake("grep", ({"kind": "claude", "session_id": "s", "snippet": "found"},))
    assert env.run("grep", "x", "--regex", "--days", "7").out == "claude  s  found\n"
    assert env.calls[-1][2]["regex"] is True and env.calls[-1][2]["days"] == 7
    assert data(env.run("grep", "x", "--json"))["hits"][0]["snippet"] == "found"
    env.fake("sessions", SessionList((Session("claude", "box1", "s1", "/w", ref="box1/a"),)))
    assert env.run("recent").out == "claude  s1  /w  open: box1/a\n"
    assert data(env.run("recent", "-n", "2", "--json"))["sessions"][0]["session_id"] == "s1"


def test_put_composes_one_message(env: SimpleNamespace) -> None:
    for name in ("a.txt", "b.txt"):
        (env.tmp / name).write_text(name)
    batches: list = []

    def upload(rec: Any, name: str, chunks: Any, *, length: int, batch: Any, actor: Any) -> Upload:
        assert b"".join(chunks) == name.encode() and length == len(name)
        batches.append(batch)
        return Upload("b1", name, f".actl/uploads/b1/{name}", "/p", length, "text/plain", True)

    env.monkeypatch.setattr(agents, "upload", upload)
    env.monkeypatch.setattr(
        sys.modules["agentctl_core.agents.uploads"],
        "compose",
        lambda text, items: f"{text}: {', '.join(item['name'] for item in items)}",
    )
    env.fake("send", env.rec)
    body = data(env.run("put", env.key, "a.txt", "b.txt", "-m", "read", "--json"))
    assert body["sent"] is True and len(body["uploads"]) == 2 and batches == [None, "b1"]
    assert env.calls[-1][1][1] == "read: a.txt, b.txt" and len(env.calls) == 1
    failed(env.run("put", env.key, "a.txt", "missing", "--json"), 2, "bad_request")
    assert len(batches) == 2  # nothing was uploaded


def test_uploads(env: SimpleNamespace) -> None:
    env.fake("uploads_list", ({"dir": "b1", "files": [{"name": "a", "bytes": 1}]},))
    assert env.run("uploads", env.key).out == "b1/a  1\n"
    env.fake("uploads_gc", ["b1"])
    assert data(env.run("uploads", env.key, "--gc", "--older-than", "1d", "--json")) == {
        "removed": ["b1"]
    }
    assert env.calls[-1][2]["older_than_s"] == 86400
    failed(env.run("uploads", env.key, "--gc", "--older-than", "soon", "--json"), 2, "bad_request")


def test_outbox_list_and_get(env: SimpleNamespace) -> None:
    env.fake("outbox_list", (OutboxFile("r.pdf", 3, 0.0),))
    assert env.run("outbox", "ls", env.key).out == "r.pdf  3\n"
    env.fake("outbox_open", (iter([b"\x00\xff"]), 2))
    raw = io.BytesIO()
    assert env.run("outbox", "get", env.key, "r", "-o", "-", out=io.TextIOWrapper(raw)).status == 0
    assert raw.getvalue() == b"\x00\xff"
    env.fake("outbox_open", (iter([b"abc"]), 3))
    assert data(env.run("outbox", "get", env.key, "r.pdf", "--json"))["bytes"] == 3
    assert (env.tmp / "r.pdf").read_bytes() == b"abc"
    failed(env.run("outbox", "get", env.key, "r.pdf", "--json"), 2, "bad_request")  # exists
    env.fake("outbox_open", NotFound("no such file"))
    failed(env.run("outbox", "get", env.key, "../x", "--json"), 4, "not_found")


def test_outbox_put_names_the_record(env: SimpleNamespace) -> None:
    env.fake("outbox_publish", {"name": "r", "bytes": 1, "rel": ".actl/outbox/r"})
    assert env.run("outbox", "put", "r", "--ref", env.key, "--move").out == "published r\n"
    assert env.calls[-1][2]["actor"].agent == f"box1/{env.key}" and env.calls[-1][2]["move"]
    failed(env.run("outbox", "put", "r", "--json"), 2, "bad_request")
    env.monkeypatch.setenv("ACTL_AGENT", "memory-other")
    assert env.run("outbox", "put", "r").status == 0
    assert env.calls[-1][2]["actor"].agent == "box1/memory-other"
    failed(env.run("outbox", "put", "r", "--ref", env.key, "--json"), 3, "inside_agent")


def test_symbols_cover_the_words(env: SimpleNamespace) -> None:
    assert set(SYMBOLS) == set(WORDS)
    rows = data(env.run("symbols", "--json"))["symbols"]
    assert [row["state"] for row in rows] == list(WORDS)
    assert len(env.run("symbols").out.splitlines()) == len(WORDS)
