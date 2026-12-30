from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agentctl_core.kernel.config import load
from agentctl_core.kernel.errors import TmuxError
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Agent, TmuxLoc
from agentctl_core.testing.tmux import FakeRunner
from agentctl_core.tmux import TmuxServer, default_server, server_for
from agentctl_core.tmux import server as server_module
from agentctl_core.tmux.panes import FORMAT, SEP

SOCKET = Path("/nowhere/t.sock")


def line(pane: str = "%3", server_pid: int = 100, session: str = "s") -> str:
    values = [pane, str(server_pid), session, "0", "w", "0", "4", "sh", "/w", "7", "0"]
    return SEP.join(values) + "\n"


def make(runner: FakeRunner, **kwargs) -> TmuxServer:
    return TmuxServer(SOCKET, tmux_bin="tm", runner=runner, **kwargs)


def test_every_command_names_the_socket_and_drops_tmux_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("TMUX", "TMUX_PANE", "ACTL_AGENT"):
        monkeypatch.setenv(name, "x")
    runner = FakeRunner()
    make(runner).run("list-sessions")
    assert runner.calls[0][:3] == ["tm", "-S", str(SOCKET)]
    assert runner.commands == [["list-sessions"]]
    env = runner.kwargs[0]["env"]
    assert not {"TMUX", "TMUX_PANE", "ACTL_AGENT"} & set(env)
    assert env["PATH"] == os.environ["PATH"]
    assert runner.kwargs[0]["stdin"] == subprocess.DEVNULL
    assert runner.kwargs[0]["timeout"] == 5.0


def test_the_binary_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTL_TMUX_BIN", "/opt/tmux")
    assert TmuxServer(SOCKET).tmux_bin == "/opt/tmux"
    monkeypatch.delenv("ACTL_TMUX_BIN")
    assert TmuxServer(SOCKET).tmux_bin == "tmux"


def test_missing_binary() -> None:
    server = TmuxServer(SOCKET, tmux_bin="/no/such/tmux")
    with pytest.raises(TmuxError, match="tmux not found"):
        server.run("list-sessions")
    assert not server.alive()


def test_timeout_failure_and_nul_become_tmux_errors() -> None:
    runner = FakeRunner()
    runner.script("a", raises=subprocess.TimeoutExpired("tm", 5))
    runner.script("b", returncode=1, stderr="nope\n")
    runner.script("c", raises=ValueError("embedded null byte"))
    server = make(runner)
    for command, text in (("a", "no answer"), ("b", "tmux b: nope"), ("c", "null byte")):
        with pytest.raises(TmuxError, match=text):
            server.run(command)


@pytest.mark.parametrize(
    "args",
    [
        ("send-keys", "-t", "%1", "-l", "--", "secret words"),
        ("new-window", "-t", "=s:", "-e", "K=secret words", "run secret words"),
    ],
)
def test_errors_do_not_quote_text_or_environment(args: tuple[str, ...]) -> None:
    runner = FakeRunner()
    runner.script(args[0], returncode=1, stderr="failed")
    with pytest.raises(TmuxError) as error:
        make(runner).run(*args)
    assert "secret" not in str(error.value) and args[0] in str(error.value)


def test_a_trailing_semicolon_is_escaped() -> None:
    runner = FakeRunner()
    make(runner).run("send-keys", "-l", "--", "a;")
    assert runner.commands[0][-1] == "a\\;"


def scripted_new_window(sessions: str) -> FakeRunner:
    runner = FakeRunner()
    runner.script("list-sessions", stdout=sessions)
    runner.script("new-window", stdout=line())
    runner.script("new-session", stdout=line())
    return runner


def test_new_window_creates_a_missing_session() -> None:
    runner = scripted_new_window("other\ns_x_y_z\n")
    info = make(runner).new_window("s", "/w", ["cat", "-u"], env={"A": "1"}, name="n")
    assert info.pane_id == "%3"
    assert runner.commands[-1] == [
        "new-session", "-d", "-P", "-F", FORMAT, "-s", "s",
        "-c", "/w", "-n", "n", "-e", "A=1", "cat", "-u",
    ]  # fmt: skip


def test_new_window_targets_an_existing_session_exactly() -> None:
    runner = scripted_new_window("a_b_c\n")
    make(runner).new_window("a.b:c", "/w", ["cat"], env={}, name="n")
    command = runner.commands[-1]
    assert command[0] == "new-window"
    assert command[command.index("-t") + 1] == "=a_b_c:"


def test_no_server_yet_means_no_sessions() -> None:
    runner = FakeRunner()
    runner.script("list-sessions", returncode=1, stderr="no server running on x")
    runner.script("new-session", stdout=line())
    make(runner).new_window("s", "/w", ["cat"], env={}, name="n")
    assert runner.commands[-1][0] == "new-session"


def test_a_lost_race_for_the_session_is_retried() -> None:
    runner = FakeRunner()
    runner.script("list-sessions", stdout="")
    runner.script("list-sessions", stdout="s\n")
    runner.script("new-session", returncode=1, stderr="duplicate session: s")
    runner.script("new-window", stdout=line())
    make(runner).new_window("s", "/w", ["cat"], env={}, name="n")
    assert [c[0] for c in runner.commands] == [
        "list-sessions",
        "new-session",
        "list-sessions",
        "new-window",
    ]


def test_other_failures_are_not_retried() -> None:
    runner = FakeRunner()
    runner.script("new-session", returncode=1, stderr="command too long")
    with pytest.raises(TmuxError, match="too long"):
        make(runner).new_window("s", "/w", ["cat"], env={}, name="n")
    assert len(runner.calls) == 2


def test_names_are_not_format_expanded() -> None:
    runner = scripted_new_window("")
    make(runner).new_window("a#b", "/w/#{x}", ["echo", "#{y}"], env={"K": "#"}, name="#(c)")
    command = runner.commands[-1]
    for option, value in (("-s", "a##b"), ("-c", "/w/##{x}"), ("-n", "##(c)"), ("-e", "K=#")):
        assert command[command.index(option) + 1] == value
    assert command[-2:] == ["echo", "#{y}"]


def test_argv_is_passed_as_separate_arguments() -> None:
    argv = ["agent", "--prompt", 'it\'s "quoted" $(rm -rf x); `y`\nnext\\line']
    runner = scripted_new_window("")
    make(runner).new_window("s", "/w", argv, env={}, name="n")
    assert runner.commands[-1][-3:] == argv


def test_a_single_argument_is_kept_from_the_users_shell() -> None:
    runner = scripted_new_window("")
    make(runner).new_window("s", "/w", ["my agent"], env={}, name="n")
    assert runner.commands[-1][-4:] == ["/bin/sh", "-c", 'exec "$0"', "my agent"]


@pytest.mark.parametrize("env", [{"1A": "x"}, {"A=B": "x"}, {"": "x"}, {"A": "x\0y"}])
def test_bad_environment_is_refused(env: dict[str, str]) -> None:
    runner = FakeRunner()
    with pytest.raises(TmuxError):
        make(runner).new_window("s", "/w", ["cat"], env=env, name="n")
    assert runner.calls == []


def test_an_empty_command_is_refused() -> None:
    with pytest.raises(TmuxError):
        make(FakeRunner()).new_window("s", "/w", [], env={}, name="n")


@pytest.mark.parametrize("pane", ["", "1", "%", "%1.0", "s:0", "%1;"])
def test_only_pane_ids_are_targets(pane: str) -> None:
    # tmux would read an empty target as the current pane
    runner = FakeRunner()
    server = make(runner)
    for act in (
        lambda: server.send_text(pane, "x"),
        lambda: server.send_keys(pane, "Enter"),
        lambda: server.capture(pane),
    ):
        with pytest.raises(TmuxError, match="pane id"):
            act()
    assert server.kill_pane(pane) is False
    assert runner.calls == []


def test_kill_pane() -> None:
    runner = FakeRunner()
    runner.script("list-panes", stdout=line())
    server = make(runner)
    assert server.kill_pane("%3") is True
    assert runner.commands[-1] == ["kill-pane", "-t", "%3"]
    assert server.kill_pane("%9") is False


def test_kill_pane_that_vanishes_meanwhile() -> None:
    runner = FakeRunner()
    runner.script("list-panes", stdout=line())
    runner.script("list-panes", stdout="")
    runner.script("kill-pane", returncode=1, stderr="can't find pane: %3")
    assert make(runner).kill_pane("%3") is False


def test_kill_server_without_a_server() -> None:
    runner = FakeRunner()
    runner.script("kill-server", returncode=1, stderr="error connecting to x")
    make(runner).kill_server()


def test_a_pane_of_a_restarted_server_is_not_the_agents_pane() -> None:
    runner = FakeRunner()
    runner.script("list-panes", stdout=line("%3", server_pid=200))
    server = make(runner, server_pid=100)
    assert server.panes() == [] and server.pane("%3") is None
    assert server.kill_pane("%3") is False
    for act in (
        lambda: server.send_text("%3", "x"),
        lambda: server.send_keys("%3", "Enter"),
        lambda: server.capture("%3"),
    ):
        with pytest.raises(TmuxError, match="gone"):
            act()
    assert {c[0] for c in runner.commands} == {"list-panes"}
    make(runner, server_pid=200).send_keys("%3", "Enter")
    assert runner.commands[-1][0] == "send-keys"


def test_server_for_a_record(tmp_path: Path) -> None:
    rec = Agent(key="fake-1", host="box1", kind="fake")
    with pytest.raises(TmuxError):
        server_for(rec)
    loc = TmuxLoc(str(tmp_path / "s"), server_pid=5, pane_id="%1")
    server = server_for(Agent(key="fake-1", host="box1", kind="fake", tmux=loc))
    assert (server.socket, server.server_pid) == (tmp_path / "s", 5)


def configured(text: str):
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(text)
    return paths


def test_default_server_uses_the_instance_socket() -> None:
    paths = Paths.from_env()
    server = default_server(paths)
    assert server.socket == paths.tmux_socket()
    assert server.socket.parent.stat().st_mode & 0o777 == 0o700


def test_default_server_uses_the_configured_socket(tmp_path: Path) -> None:
    paths = configured('[tmux]\nsocket = "/tmp/x.sock"\n')
    assert default_server(paths, load(paths)).socket == Path("/tmp/x.sock")


@pytest.mark.parametrize("socket", ["relative.sock", "/tmp/" + "a" * 100])
def test_unusable_socket_paths_are_refused(socket: str) -> None:
    paths = configured(f'[tmux]\nsocket = "{socket}"\n')
    with pytest.raises(TmuxError):
        default_server(paths)


def test_socket_directory_is_created_private(tmp_path: Path) -> None:
    old = os.umask(0o277)
    try:
        server_module.ensure_socket_dir(tmp_path / "d")
    finally:
        os.umask(old)
    assert (tmp_path / "d").stat().st_mode & 0o777 == 0o700
    server_module.ensure_socket_dir(tmp_path / "d")


def test_socket_directory_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "real").mkdir(mode=0o700)
    (tmp_path / "link").symlink_to(tmp_path / "real")
    (tmp_path / "file").write_text("")
    (tmp_path / "open").mkdir()
    (tmp_path / "open").chmod(0o750)
    for name, reason in (
        ("link", "not a directory"),
        ("file", "not a directory"),
        ("open", "open"),
    ):
        with pytest.raises(TmuxError, match=reason):
            server_module.ensure_socket_dir(tmp_path / name)
    info = os.lstat(tmp_path / "real")
    foreign = os.stat_result((*info[:4], info.st_uid + 1, *info[5:10]))
    monkeypatch.setattr(os, "lstat", lambda _path: foreign)
    with pytest.raises(TmuxError, match="another user"):
        server_module.ensure_socket_dir(tmp_path / "real")
