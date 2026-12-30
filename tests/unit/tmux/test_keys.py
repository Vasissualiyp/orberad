from __future__ import annotations

import re
from pathlib import Path

import pytest

from agentctl_core.kernel.errors import TmuxError
from agentctl_core.testing.tmux import FakeRunner
from agentctl_core.tmux import TmuxServer


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def server(runner: FakeRunner) -> TmuxServer:
    return TmuxServer(Path("/s"), runner=runner)


@pytest.mark.parametrize("text", ["hello", "-n --help", "a" * 200, "$(x) 'q'"])
def test_short_text_is_typed_literally(server: TmuxServer, runner: FakeRunner, text: str) -> None:
    server.send_text("%1", text)
    assert runner.commands == [["send-keys", "-t", "%1", "-l", "--", text]]


@pytest.mark.parametrize("text", ["a" * 201, "one\ntwo", "one\rtwo", "-x\n", "é" * 300])
def test_long_or_multi_line_text_is_pasted(
    server: TmuxServer, runner: FakeRunner, text: str
) -> None:
    server.send_text("%1", text)
    load, paste = runner.commands
    name = load[2]
    assert re.fullmatch(r"actl-[0-9a-f]{32}", name)
    assert load == ["load-buffer", "-b", name, "-"]
    assert runner.inputs[0] == text.encode()
    assert paste == ["paste-buffer", "-d", "-p", "-b", name, "-t", "%1"]


def test_a_failed_paste_deletes_the_buffer(server: TmuxServer, runner: FakeRunner) -> None:
    runner.script("paste-buffer", returncode=1, stderr="can't find pane")
    runner.script("delete-buffer", returncode=1, stderr="no buffer")
    with pytest.raises(TmuxError, match="can't find pane"):
        server.send_text("%1", "a\nb")
    assert [c[0] for c in runner.commands] == ["load-buffer", "paste-buffer", "delete-buffer"]
    assert runner.commands[2][2] == runner.commands[0][2]


def test_text_that_is_not_unicode_is_refused(server: TmuxServer, runner: FakeRunner) -> None:
    with pytest.raises(TmuxError):
        server.send_text("%1", "\udcff\n")
    assert runner.calls == []


def test_nothing_to_send(server: TmuxServer, runner: FakeRunner) -> None:
    server.send_text("%1", "")
    server.send_keys("%1")
    assert runner.calls == []


def test_named_keys(server: TmuxServer, runner: FakeRunner) -> None:
    server.send_keys("%1", "Escape", "C-c", "1", "-")
    assert runner.commands == [["send-keys", "-t", "%1", "--", "Escape", "C-c", "1", "-"]]
