"""The tmux layer against a real tmux server on a socket of its own."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agentctl_core.kernel.errors import TmuxError
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Agent
from agentctl_core.testing.tmux import wait_for, wait_for_text
from agentctl_core.tmux import TmuxServer, default_server, server_for


@pytest.fixture
def calls() -> list[list[str]]:
    return []


@pytest.fixture
def server(tmux_socket: Path, real_tmux_bin: str, calls: list[list[str]]) -> TmuxServer:
    def runner(argv, **kwargs):
        calls.append(list(argv))
        kwargs.setdefault("check", False)
        return subprocess.run(argv, **kwargs)  # noqa: PLW1510

    yield TmuxServer(tmux_socket, tmux_bin=real_tmux_bin, runner=runner)
    assert all(argv[1:3] == ["-S", str(tmux_socket)] for argv in calls)


def window(server: TmuxServer, script: str, *, session: str = "work"):
    return server.new_window(session, "/", ["sh", "-c", script], env={}, name="t")


def copy_to(path: Path) -> str:
    # `stty -echo` keeps the screen short; the file holds exactly what the program read.
    return f"stty -echo; printf 'ready\\n'; exec cat > '{path}'"


def test_window_text_keys_and_kill(server: TmuxServer, tmp_path: Path) -> None:
    pane = window(server, "trap : INT; printf '%s\\n' ready; cat; printf 'gone\\n'; sleep 30")
    assert pane.pane_id.startswith("%") and pane.session == "work"
    wait_for_text(server, pane.pane_id, "ready")
    server.send_text(pane.pane_id, "-typed text;")
    server.send_keys(pane.pane_id, "Enter")
    wait_for_text(server, pane.pane_id, r"(?s)-typed text;.*-typed text;")
    assert server.alive()
    assert [p.pane_id for p in server.panes()] == [pane.pane_id]
    server.send_keys(pane.pane_id, "C-c")
    wait_for_text(server, pane.pane_id, "gone")  # printed once cat has ended
    assert server.kill_pane(pane.pane_id) is True
    assert server.pane(pane.pane_id) is None
    assert server.kill_pane(pane.pane_id) is False
    with pytest.raises(TmuxError):
        server.capture(pane.pane_id)


@pytest.mark.parametrize(
    "text",
    [
        "\n".join(f"line {i} — ünïcode $(x) 'q' \\ ; " + "z" * 30 for i in range(10)) + ";",
        "short ü — text;",
        "-l",
        "x\\;",
    ],
)
def test_text_arrives_whole(server: TmuxServer, tmp_path: Path, text: str) -> None:
    out = tmp_path / "typed"
    pane = window(server, copy_to(out))
    wait_for_text(server, pane.pane_id, "ready")
    server.send_text(pane.pane_id, text)
    server.send_keys(pane.pane_id, "Enter")
    wait_for(lambda: out.exists() and out.read_text(encoding="utf-8") == text + "\n")
    assert server.run("list-buffers") == ""


def test_a_full_screen_capture_and_size(server: TmuxServer) -> None:
    pane = window(server, "printf '\\033[?1049h\\033[31mred\\033[0m ü'; sleep 30")
    wait_for_text(server, pane.pane_id, "red ü")
    shot = server.capture(pane.pane_id, ansi=True)
    assert shot.alt and "\x1b[31m" in shot.text
    assert shot.cols > 0 and shot.rows > 0 and shot.cursor == (5, 0)


def test_environment_names_and_directories_are_taken_literally(
    server: TmuxServer, tmp_path: Path
) -> None:
    odd = tmp_path / "#{pid} #S it's;"
    odd.mkdir()
    value = "a b $(x) #{pid};"
    script = 'printf "%s|%s\\n" "$ACTL_AGENT" "$ODD"; pwd; sleep 30'
    env = {"ACTL_AGENT": "fake-1", "ODD": value}
    pane = server.new_window(
        "s#1.2:3 x\\", str(odd), ["sh", "-c", script], env=env, name="n#{pid}#(id);"
    )
    text = wait_for_text(server, pane.pane_id, r"it's;")
    assert f"fake-1|{value}" in text
    assert server.pane(pane.pane_id).cwd == str(odd)
    assert pane.window_name == "n#{pid}#(id);"
    assert pane.session == "s#1_2_3 x_"
    # a second window finds the session again
    second = server.new_window(
        "s#1.2:3 x\\", str(odd), ["sh", "-c", "sleep 30"], env={}, name="second"
    )
    assert second.session == pane.session
    assert server.run("list-sessions", "-F", "#{session_name}") == pane.session + "\n"


def test_a_session_name_is_never_matched_by_prefix(server: TmuxServer) -> None:
    window(server, "sleep 30", session="abcdef")
    other = window(server, "sleep 30", session="abc")
    assert other.session == "abc"


def test_the_callers_tmux_and_agent_variables_stay_out(
    server: TmuxServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUX", "/elsewhere,1,0")
    monkeypatch.setenv("ACTL_AGENT", "fake-parent")
    pane = window(server, 'echo "agent=[$ACTL_AGENT]"; sleep 30')
    wait_for_text(server, pane.pane_id, r"agent=\[\]")


def test_no_server(server: TmuxServer) -> None:
    assert server.panes() == []
    assert server.pane("%0") is None
    assert server.kill_pane("%0") is False
    assert not server.alive()
    server.kill_server()


def test_a_restarted_server_does_not_inherit_the_old_panes(server: TmuxServer) -> None:
    first = window(server, "sleep 30")
    server.kill_server()
    wait_for(lambda: not server.alive())
    second = window(server, "sleep 30")
    assert second.pane_id == first.pane_id and second.server_pid != first.server_pid
    old = TmuxServer(server.socket, tmux_bin=server.tmux_bin, server_pid=first.server_pid)
    assert old.kill_pane(first.pane_id) is False
    with pytest.raises(TmuxError, match="gone"):
        old.send_text(first.pane_id, "for the old agent")
    assert server.pane(second.pane_id) is not None


def test_the_instance_socket_and_a_records_server(real_tmux_bin: str) -> None:
    server = default_server(Paths.from_env())
    assert server.socket.parent == Path(f"/tmp/actl-{os.getuid()}")
    try:
        pane = window(server, "echo mine; sleep 30")
        rec = Agent(key="fake-1", host="box1", kind="fake", tmux=pane.loc(server.socket))
        wait_for_text(server_for(rec), pane.pane_id, "mine")
    finally:
        server.kill_server()
