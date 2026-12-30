from __future__ import annotations

from pathlib import Path

import pytest

from agentctl_core.kernel.errors import TmuxError
from agentctl_core.model.types import TmuxLoc
from agentctl_core.testing.tmux import FakeRunner
from agentctl_core.tmux import PaneInfo, TmuxServer
from agentctl_core.tmux.panes import FORMAT, SEP, parse

GOOD = ["%1", "10", "s", "2", "a window: with spaces", "1", "42", "cat", "/a dir", "99", "0"]


def test_parsing_skips_malformed_lines() -> None:
    lines = [
        SEP.join(GOOD),
        "junk",
        SEP.join(GOOD[:-1]),
        SEP.join([*GOOD, "extra"]),
        SEP.join(["%2", "ten", *GOOD[2:]]),
        SEP.join(["%3", *GOOD[1:-1], "1"]),
        "",
    ]
    first, second = parse("\n".join(lines))
    assert first == PaneInfo(
        "%1", 10, "s", 2, "a window: with spaces", 1, 42, "cat", "/a dir", 99, False
    )
    assert (second.pane_id, second.dead) == ("%3", True)


def test_location() -> None:
    [info] = parse(SEP.join(GOOD))
    assert info.loc(Path("/s")) == TmuxLoc("/s", 10, "%1", "s", 2, "a window: with spaces", 1)


def test_listing() -> None:
    runner = FakeRunner()
    runner.script("list-panes", stdout=SEP.join(GOOD) + "\n")
    server = TmuxServer(Path("/s"), runner=runner)
    assert [p.pane_id for p in server.panes()] == ["%1"]
    assert runner.commands == [["list-panes", "-a", "-F", FORMAT]]
    assert server.pane("%1").pane_pid == 42
    assert server.pane("%7") is None


@pytest.mark.parametrize(
    "stderr",
    [
        "no server running on /tmp/x",
        "error connecting to /tmp/x (No such file or directory)",
        "server exited unexpectedly",
        "lost server",
    ],
)
def test_no_server_means_no_panes(stderr: str) -> None:
    runner = FakeRunner()
    runner.script("list-panes", returncode=1, stderr=stderr)
    assert TmuxServer(Path("/s"), runner=runner).panes() == []


def test_other_failures_are_reported() -> None:
    runner = FakeRunner()
    runner.script("list-panes", returncode=1, stderr="unknown option")
    with pytest.raises(TmuxError):
        TmuxServer(Path("/s"), runner=runner).panes()
