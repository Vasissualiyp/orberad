"""The agent commands of `actl`, over a fake tmux server and an in-memory harness."""

from __future__ import annotations

import importlib
import io
import json
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import rails, records
from agentctl_core.auth.contrib import Auth
from agentctl_core.cli import ls, main
from agentctl_core.cli.contrib import Commands
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    # The tests may run inside an agent: the caller is a person unless ACTL_AGENT says otherwise.
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    tmux = FakeTmux()
    harness = InMemoryHarness()
    ctx = make_context(tmp_path, tmux=tmux, clock=FakeClock())
    restore_context = records.use(ctx)
    restore_harness = install_harness(harness)
    project = tmp_path / "demo-project"
    project.mkdir()
    monkeypatch.chdir(project)
    config = Config({"agents": {"default_kind": "memory"}})
    booted = boot([CorePoints(), Harnesses(), Auth(), Commands()], paths=ctx.paths, config=config)

    def run(*argv: str) -> SimpleNamespace:
        out, err = io.StringIO(), io.StringIO()
        status = main.run(list(argv), booted, out, err)
        return SimpleNamespace(status=status, out=out.getvalue(), err=err.getvalue())

    def new(prompt: str | None = None) -> str:
        done = run("new", "--json", *([prompt] if prompt else []))
        assert done.status == 0, done.err
        return json.loads(done.out)["card"]["key"]

    yield SimpleNamespace(
        tmux=tmux, harness=harness, ctx=ctx, project=project, run=run, new=new, booted=booted
    )
    restore_harness()
    restore_context()


def card(done: SimpleNamespace) -> dict:
    assert done.status == 0, done.err
    return json.loads(done.out)["card"]


def test_new_uses_the_configured_kind_and_this_directory(env: SimpleNamespace) -> None:
    made = card(env.run("new", "--json", "fix the parser"))
    assert (made["kind"], made["cwd"], made["word"]) == ("memory", str(env.project), "working")
    assert made["title"] == "fix the parser"
    assert env.harness.launches[0].prompt == "fix the parser"


def test_new_passes_every_option(env: SimpleNamespace) -> None:
    other = env.project / "sub"
    other.mkdir()
    made = card(
        env.run(
            "new", "-k", "memory", "-C", "sub", "--model", "m1", "--name", "n1",
            "--session", "work", "--json",
        )
    )  # fmt: skip
    assert (made["cwd"], made["model"], made["name"]) == (str(other), "m1", "n1")
    assert env.tmux.windows[0]["session"] == "work"


def test_new_prints_the_card_and_how_to_look(env: SimpleNamespace) -> None:
    done = env.run("new", "hello there")
    first, hint = done.out.splitlines()
    sid = hint.rsplit(" ", 1)[1]
    assert hint == f"see it with: actl peek {sid}"
    (rec,) = env.ctx.store.all()
    assert rec.name and first.startswith(f"{sid}  {rec.name}  working  hello there")


def test_new_in_a_worktree_passes_the_name(env: SimpleNamespace, monkeypatch) -> None:
    from agentctl_core import agents

    seen, real = [], agents.start

    def start(spec):
        seen.append(spec.worktree)
        return real(replace(spec, worktree=None))

    monkeypatch.setattr(agents, "start", start)
    for argv in (("--worktree",), ("--worktree", "side"), ()):
        assert env.run("new", *argv).status == 0
    assert seen == ["", "side", None]


@pytest.mark.parametrize(
    ("argv", "status", "code"),
    [
        (["new", "-k", "nothing"], 4, "not_found"),
        (["new", "-C", "missing-directory"], 2, "bad_request"),
        (["send", "nobody", "hi"], 4, "not_found"),
        (["peek", "nobody"], 4, "not_found"),
        (["kill", "nobody", "--yes"], 4, "not_found"),
        (["new", "--unknown-option"], 2, "bad_request"),
        (["send", "ref"], 2, "bad_request"),
        (["peek", "ref", "-n", "many"], 2, "bad_request"),
        (["nosuch"], 2, "bad_request"),
        (["--json"], 2, "bad_request"),
    ],
)
def test_errors_and_their_exit_codes(
    env: SimpleNamespace, argv: list[str], status: int, code: str
) -> None:
    done = env.run(*argv, "--json")
    if argv == ["--json"]:  # no command at all: the help
        assert done.status == 2 and "COMMAND" in done.out
        return
    assert done.status == status and done.out == ""
    assert json.loads(done.err)["code"] == code


def test_an_error_without_json_is_one_line(env: SimpleNamespace) -> None:
    done = env.run("peek", "nobody")
    assert done.err == "actl: no agent 'nobody'\n" and done.out == ""


def test_an_ambiguous_ref_lists_the_candidates(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentctl_core.model import ids

    monkeypatch.setattr(ids, "sid", lambda host, key: "abc123")
    env.new(), env.new()
    done = env.run("peek", "abc123", "--json")
    assert done.status == 4 and len(json.loads(done.err)["candidates"]) == 2


def test_ls_is_empty_then_lists_and_filters(env: SimpleNamespace) -> None:
    assert env.run("ls").out == "no agents\n"
    empty = json.loads(env.run("ls", "--json").out)
    assert empty["cards"] == []
    assert [(h["name"], h["local"]) for h in empty["hosts"]] == [("box1", True)]
    first, second = env.new("first task"), env.new("second task")
    assert env.run("kill", first, "--yes").status == 0
    alive = json.loads(env.run("ls", "--json").out)["cards"]
    assert [c["key"] for c in alive] == [second]
    every = json.loads(env.run("--json", "ls", "-a").out)["cards"]
    assert {c["key"] for c in every} == {first, second}
    table = env.run("ls", "--all").out.splitlines()
    assert table[0].split() == ["SID", "NAME", "STATE", "TITLE", "PLACE", "AGE"]
    assert len(table) == 3 and "second task" in table[1] and "dead" in table[2]
    named = {c["key"]: c["name"] for c in every}
    assert table[1].split()[1] == named[second] and table[2].split()[1] == named[first]
    assert "\033" not in "".join(table)


def test_ls_main_leaves_out_subagents(env: SimpleNamespace) -> None:
    from agentctl_core.model.types import Agent

    parent = env.new("parent")
    now = env.ctx.store.get(parent).state_since
    child = Agent(key="memory-child", host="box1", kind="memory", parent=parent, state_since=now)
    env.ctx.store.create(child)
    assert len(json.loads(env.run("ls", "--json").out)["cards"]) == 2
    assert [c["key"] for c in json.loads(env.run("ls", "--main", "--json").out)["cards"]] == [
        parent
    ]
    assert "↳" in env.run("ls").out


def test_the_table_fits_a_terminal_and_colours_only_there(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.new("宽" * 60)
    monkeypatch.setenv("COLUMNS", "60")
    monkeypatch.delenv("NO_COLOR", raising=False)
    for no_colour, coloured in (("", True), ("1", False)):
        monkeypatch.setenv("NO_COLOR", no_colour)
        out = Terminal()
        assert main.run(["ls"], env.booted, out, io.StringIO()) == 0
        assert ("\033[36m" in out.getvalue()) is coloured
        from agentctl_core.cli import output
        from agentctl_core.kernel.text import strip_ansi

        lines = strip_ansi(out.getvalue()).splitlines()
        assert all(output.width(line) <= 60 for line in lines) and "…" in lines[1]


def test_agent_text_cannot_drive_the_terminal(env: SimpleNamespace) -> None:
    key = env.new()
    env.ctx.store.set_fields(key, {"label": "a\033]0;title\007b\u202ec\rd"}, source="cli")
    out = env.run("ls").out
    assert "ab" in out and not set("\033\007\u202e\r") & set(out)


def test_age_units() -> None:
    since = "2030-01-01T00:00:00+00:00"
    from agentctl_core.kernel.clock import parse

    start = parse(since)
    ages = [ls.age(since, start + s) for s in (-5, 0, 59, 60, 3600, 90000)]
    assert ages == ["0s", "0s", "59s", "1m", "1h", "1d"]
    assert ls.age("") == ls.age("not a time") == ""


def test_send_joins_the_words_and_reports(env: SimpleNamespace) -> None:
    key = env.new()
    done = env.run("send", key, "run", "the", "tests")
    assert done.status == 0 and done.out.startswith("sent to ")
    assert env.harness.submitted == [(key, "run the tests")]
    sent = json.loads(env.run("send", f"box1/{key}", "again", "--json").out)
    assert sent["sent"] is True and sent["card"]["word"] == "working"


def test_send_text_after_two_dashes_is_text(env: SimpleNamespace) -> None:
    key = env.new()
    assert env.run("send", key, "--", "--json", "-x").status == 0
    assert env.harness.submitted[-1][1] == "--json -x"


def test_send_reads_stdin_and_can_only_type(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = env.new()
    monkeypatch.setattr(sys, "stdin", io.StringIO("line one\nline two\n"))
    assert env.run("send", key, "-").status == 0
    assert env.harness.submitted[-1][1] == "line one\nline two\n"
    assert env.run("send", key, "draft", "--no-enter").status == 0
    assert env.tmux.sent[-1][1] == "draft" and len(env.harness.submitted) == 1


def test_send_refuses_stdin_that_is_too_long_or_not_text(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = env.new()
    monkeypatch.setattr(sys, "stdin", io.StringIO("x" * 200_000))
    assert env.run("send", key, "-").status == 2
    binary = io.TextIOWrapper(io.BytesIO(b"\xff\xfe\x00"), encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", binary)
    assert env.run("send", key, "-").status == 2
    assert env.harness.submitted == []


def test_send_stale_and_permission(env: SimpleNamespace) -> None:
    key = env.new()
    done = env.run("send", key, "hi", "--expect-since", "2000-01-01T00:00:00+00:00", "--json")
    body = json.loads(done.err)
    assert done.status == 5 and body["code"] == "stale" and body["state"] == "idle"
    env.ctx.store.set_state(key, "needs_permission", source="hook", event="x")
    assert env.run("send", key, "hi").status == 3
    assert env.run("send", key, "hi", "--force").status == 0


def test_peek(env: SimpleNamespace) -> None:
    key = env.new()
    env.tmux.screen = "one\ntwo\033[31m\x07"
    assert env.run("peek", key).out == "one\ntwo\n"
    assert env.run("peek", key, "--ansi").out == "one\ntwo\033[31m\x07\n"
    pane = json.loads(env.run("peek", key, "-n", "7", "--json").out)
    assert pane["text"] == env.tmux.screen and env.tmux.captures[-1]["lines"] == 7


def answering(monkeypatch: pytest.MonkeyPatch, text: str, *, tty: bool = True) -> None:
    stdin = Terminal(text) if tty else io.StringIO(text)
    monkeypatch.setattr(sys, "stdin", stdin)


@pytest.mark.parametrize(("answer", "killed"), [("y\n", True), (" YES \n", True), ("n\n", False),
                                                 ("\n", False), ("", False)])  # fmt: skip
def test_kill_asks_first(
    env: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    answer: str,
    killed: bool,
) -> None:
    key = env.new('the "task"')
    answering(monkeypatch, answer)
    done = env.run("kill", key)
    assert done.status == (0 if killed else 1)
    question = capsys.readouterr().err.partition("actl:")[0]
    assert question.startswith("Kill ") and question.endswith('"the "task""? [y/N] ')
    assert (env.ctx.store.get(key).state == "dead") is killed
    assert bool(env.tmux.killed) is killed


def test_kill_without_a_terminal_needs_yes(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = env.new()
    answering(monkeypatch, "y\n", tty=False)
    done = env.run("kill", key)
    assert done.status == 2 and "use --yes" in done.err and env.tmux.killed == []
    made = env.run("kill", key, "--yes", "--json")
    assert json.loads(made.out)["killed"] is True and card(made)["word"] == "dead"


def test_a_refused_kill_asks_nothing(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    key = env.new()
    assert env.run("kill", key, "--yes").status == 0
    answering(monkeypatch, "y\n")
    assert env.run("kill", key).status == 3
    assert env.run("kill", env.new(), "--expect-since", "2000-01-01T00:00:00Z").status == 5
    assert capsys.readouterr().err == ""


def test_an_agent_may_end_only_what_it_started(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = env.new()
    monkeypatch.setenv("ACTL_AGENT", "memory-caller")
    done = env.run("kill", mine, "--yes", "--json")
    assert done.status == 3 and json.loads(done.err)["code"] == "inside_agent"
    child = env.new()
    assert env.run("kill", child, "--yes").status == 0
    assert env.run("send", mine, "--force", "hi").status == 3


def test_an_agents_message_never_passes_as_the_persons(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, sender = env.new(), env.new()
    records = importlib.import_module("agentctl_core.agents.records")
    said = lambda key: records.context().store.get(key).last_prompt  # noqa: E731
    assert env.run("send", target, "hi").status == 0 and said(target) == "hi"
    monkeypatch.setenv("ACTL_AGENT", sender)
    assert env.run("send", target, "hi").status == 0
    assert said(target).startswith("[actl-message from=") and f"/{sender} hop=1/3]\nhi" in said(
        target
    )
    monkeypatch.setenv("ACTL_AGENT", "memory-stranger")
    assert env.run("send", target, "hi").status == 0
    assert said(target) == "[actl-message from=unknown hop=1/3]\nhi"


def test_an_agent_has_one_message_count_for_its_tools_and_its_command_line(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentctl_core.kernel.errors import RateLimited
    from agentctl_core.mcp import identity, writes

    target, sender = env.new(), env.new()
    monkeypatch.setenv("ACTL_AGENT", sender)
    caller = identity.caller()
    for _ in range(3):
        writes.send({"ref": target, "text": "by tool"}, caller)
    for _ in range(3):
        assert env.run("send", target, "by command").status == 0
    refused = env.run("send", target, "seventh")  # 6 to one agent in 10 minutes, counted once
    assert refused.status == 3 and "too many requests" in refused.err
    with pytest.raises(RateLimited):
        writes.send({"ref": target, "text": "by tool"}, caller)
    other = env.new()
    file = env.project / "notes.txt"
    file.write_text("x")
    assert env.run("put", other, str(file)).status == 0  # a file sent is a message too
    stamped = records.context().store.get(other).last_prompt
    assert stamped.startswith(f"[actl-message from=box1/{sender} hop=1/3]")

    monkeypatch.delenv("ACTL_AGENT")  # a person is never limited
    for _ in range(45):
        assert env.run("send", target, "from the person").status == 0


def test_an_agents_kill_name_and_group_on_the_command_line_count_as_its_tools_do(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentctl_core.agents import rates

    monkeypatch.setattr(rates, "LIMITS", {**rates.LIMITS, "rename": (1, 3600.0)})
    monkeypatch.setitem(rates.LIMITS, "group", (1, 3600.0))
    monkeypatch.setitem(rates.LIMITS, "kill", (1, 3600.0))
    me = env.new()
    monkeypatch.setenv("ACTL_AGENT", me)
    one, two = env.new(), env.new()  # its workers
    assert env.run("name", one, "first").status == 0
    assert env.run("name", one, "second").status == 3
    assert env.run("group", "new", "lab").status == 0
    assert env.run("group", "new", "lab2").status == 3
    assert env.run("kill", one, "--yes").status == 0
    assert env.run("kill", two, "--yes").status == 3
    monkeypatch.delenv("ACTL_AGENT")
    assert env.run("name", two, "again").status == 0
    assert env.run("name", two, "and-again").status == 0
    assert env.run("kill", two, "--yes").status == 0
