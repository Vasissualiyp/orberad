"""The sweep and the menu reader against a real tmux."""

import shlex
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.agents import records, watch
from agentctl_core.harness.screen import read_menu
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.testing.tmux import wait_for
from agentctl_core.tmux.server import TmuxServer

PERSON = Actor("cli", human=True)


@pytest.fixture
def context(real_tmux_bin, monkeypatch):
    monkeypatch.setattr(records, "_current", None)
    ctx = records.context()
    yield ctx
    ctx.tmux().kill_server()


def test_a_killed_pane_is_seen(context, tmp_path: Path) -> None:
    rec = agents.start(StartSpec(kind="fake", cwd=str(tmp_path), actor=PERSON))
    wait_for(lambda: agents.get(rec.key).session_id)
    assert watch.sweep().dead == ()
    context.tmux().kill_pane(rec.tmux.pane_id)
    assert watch.sweep().dead == (rec.key,)
    assert agents.get(rec.key).state == "dead"


def test_a_trust_menu_is_read_from_a_capture(tmp_path: Path, tmux_server: TmuxServer) -> None:
    lines = [
        " Do you trust the files in this folder?",
        "",
        " ❯ No, exit",
        "   Yes, I trust this folder",
        "",
        " Enter to confirm · Esc to cancel",
    ]
    script = f"printf '%s\\n' {shlex.join(lines)}; sleep 60"
    pane = tmux_server.new_window("t", str(tmp_path), ["/bin/sh", "-c", script], env={}, name="t")
    wait_for(lambda: "Esc to cancel" in tmux_server.capture(pane.pane_id).text)
    menu = read_menu(tmux_server.capture(pane.pane_id).text)
    assert menu and menu.labels() == ("No, exit", "Yes, I trust this folder")
    assert menu.focus() == 0
