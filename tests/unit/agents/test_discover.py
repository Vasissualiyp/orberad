import importlib
import os
import socket

import pytest

from agentctl_core import agents
from agentctl_core.agents import watch
from agentctl_core.kernel import config
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor
from agentctl_core.tmux.panes import PaneInfo

discover = importlib.import_module("agentctl_core.agents.discover")


def pane(number: int, command: str, activity: int = 1) -> PaneInfo:
    where = ("main", 0, "w", 0, 100 + number)
    return PaneInfo(f"%{number}", 77, *where, command, "/w/demo", activity, False)


@pytest.fixture
def extra(env, tmp_path, monkeypatch):
    path = tmp_path / "x.sock"
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path))
    env.ctx.paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    env.ctx.paths.config_file.write_text(
        f'[discover]\nextra_sockets = ["{path}", "/nonexistent"]\n'
    )
    env.ctx.config = config.load(env.ctx.paths)
    from agentctl_core.testing.agents import FakeTmux

    fake = FakeTmux(path)
    fake.run = lambda *args: "node: opencode session\n"
    monkeypatch.setattr(discover, "TmuxServer", lambda p: fake)
    monkeypatch.setattr(discover, "_seen", {})
    yield fake
    server.close()


def add(fake, p: PaneInfo, screen: str = "") -> None:
    fake.live[p.pane_id] = p
    fake.screens[p.pane_id] = [screen]


def test_harness_panes_become_discovered_records(env, extra) -> None:
    add(extra, pane(1, "claude"), "✻ Thinking… (3s · esc to interrupt)")
    add(extra, pane(2, ".codex-wrapped"), "Run it?\n❯ 1. Yes\n  2. No\nEsc to cancel")
    add(extra, pane(3, "node"))
    add(extra, pane(4, "bash"))
    discover.sweep_extra(None)
    found = {r.key: r for r in env.ctx.store.all()}
    assert sorted(found) == ["claude-tmux77-1", "codex-tmux77-2", "opencode-tmux77-3"]
    claude, codex = found["claude-tmux77-1"], found["codex-tmux77-2"]
    assert (claude.origin, claude.state, claude.project) == ("discovered", "working", "demo")
    assert claude.tmux.socket == str(extra.socket)
    assert codex.state == "needs_permission" and len(codex.permission.options) == 2
    with pytest.raises(Refused) as caught:
        agents.send("box1/claude-tmux77-1", "hi", actor=Actor("cli", human=True))
    assert caught.value.code == "unsupported"


def test_a_changed_screen_moves_the_state_and_a_hooked_record_is_left(env, extra) -> None:
    add(extra, pane(1, "claude"), "esc to interrupt")
    discover.sweep_extra(None)
    add(extra, pane(1, "claude", activity=2), "❯ \n")
    discover.sweep_extra(None)
    assert env.ctx.store.get("claude-tmux77-1").state == "idle"
    env.ctx.store.set_fields("claude-tmux77-1", {"transcript_path": "/w/t"}, source="hook")
    add(extra, pane(1, "claude", activity=3), "esc to interrupt")
    discover.sweep_extra(None)
    assert env.ctx.store.get("claude-tmux77-1").state == "idle"


def test_a_socket_of_someone_else_is_skipped(env, extra, monkeypatch) -> None:
    add(extra, pane(1, "claude"))
    monkeypatch.setattr(os, "getuid", lambda: 12345)
    discover.sweep_extra(None)
    assert env.ctx.store.all() == []


def test_a_gone_pane_is_dead_through_the_watcher(env, extra, monkeypatch) -> None:
    add(extra, pane(1, "claude"))
    watch.sweep()
    assert env.ctx.store.get("claude-tmux77-1").state == "idle"
    monkeypatch.setattr(agents.records, "server_for", lambda rec: extra)
    extra.live.clear()
    watch.sweep()
    assert env.ctx.store.get("claude-tmux77-1").state == "dead"
