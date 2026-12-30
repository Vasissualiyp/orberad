from __future__ import annotations

from pathlib import Path

import pytest

from agentctl_core.testing.tmux import FakeRunner
from agentctl_core.tmux import TmuxServer


def run(size: str, screen: str = "a\n", **kwargs):
    runner = FakeRunner()
    runner.script("display-message", stdout=size)
    runner.script("capture-pane", stdout=screen)
    pane = TmuxServer(Path("/s"), runner=runner).capture("%1", **kwargs)
    return pane, runner.commands[1]


def test_a_shell_is_captured_with_joined_lines() -> None:
    pane, command = run("80 24 0 3 5\n", "one\n\ntwo\n   \n\n")
    assert command == ["capture-pane", "-p", "-J", "-t", "%1", "-S", "-200"]
    assert pane.text == "one\n\ntwo"
    assert (pane.cols, pane.rows, pane.alt, pane.cursor) == (80, 24, False, (3, 5))
    assert (pane.ansi, pane.pane_id) == (False, "%1")
    assert pane.ts > 0


def test_a_full_screen_program_is_not_joined() -> None:
    pane, command = run("100 30 1 0 0\n", lines=10)
    assert command == ["capture-pane", "-p", "-t", "%1", "-S", "-10"]
    assert pane.alt


def test_colours_and_blank_rows_with_escape_codes() -> None:
    pane, command = run("80 24 0 0 0\n", "\x1b[31mred\x1b[0m\n\x1b[0m  \n\n", ansi=True)
    assert "-e" in command
    assert pane.text == "\x1b[31mred\x1b[0m" and pane.ansi


@pytest.mark.parametrize(("lines", "start"), [(0, "-0"), (-3, "-0"), (10**9, "-5000")])
def test_history_is_bounded(lines: int, start: str) -> None:
    _, command = run("80 24 0 0 0\n", lines=lines)
    assert command[-1] == start


def test_an_unreadable_size_is_unknown() -> None:
    pane, _ = run("\n")
    assert (pane.cols, pane.rows, pane.alt, pane.cursor) == (None, None, False, None)
