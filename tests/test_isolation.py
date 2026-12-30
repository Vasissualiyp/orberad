"""The isolation of agentctl_core.testing.isolation works, here and in a plugin's tests."""

from __future__ import annotations

import os
import secrets
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest


def test_homes_are_temporary(tmp_path: Path) -> None:
    assert Path(os.environ["ACTL_HOME"]).is_relative_to(tmp_path)
    assert Path(os.environ["HOME"]).is_relative_to(tmp_path)
    assert os.environ["ACTL_HOST_NAME"] == "box1"
    assert "TMUX" not in os.environ


@pytest.mark.parametrize(
    "tool", ["ssh", "tmux", "tailscale", "claude", "codex", "opencode", "curl"]
)
def test_external_tools_are_stubbed(tool: str) -> None:
    result = subprocess.run([tool, "--version"], capture_output=True, text=True, check=False)
    assert result.returncode == 97
    assert "blocked in tests" in result.stderr


def test_tmux_bin_points_at_the_stub() -> None:
    assert Path(os.environ["ACTL_TMUX_BIN"]).parent.name == "bin"
    assert subprocess.run([os.environ["ACTL_TMUX_BIN"]], check=False).returncode == 97


def test_outside_connections_are_blocked() -> None:
    with socket.socket() as s, pytest.raises(OSError, match="loopback"):
        s.connect(("192.0.2.1", 80))
    with pytest.raises(OSError, match="resolve"):
        socket.getaddrinfo("example.com", 443)


def test_loopback_and_unix_sockets_work(tmp_path: Path) -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=5):
            pass
    path = str(tmp_path / "s.sock")
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(path)
        server.listen(1)
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(path)


def test_real_tmux_is_opt_in(real_tmux_bin: str) -> None:
    result = subprocess.run([real_tmux_bin, "-V"], capture_output=True, text=True, check=True)
    assert result.stdout.startswith("tmux")


def test_stubs_are_generated_outside_the_tree() -> None:
    stub = Path(os.environ["ACTL_TMUX_BIN"])
    assert not stub.is_relative_to(Path(__file__).resolve().parent.parent)
    assert os.environ["PATH"].split(os.pathsep)[0] == str(stub.parent)


PLUGIN_TEST = """
import os, socket, subprocess
from pathlib import Path
import pytest

def test_isolated(tmp_path):
    assert Path(os.environ["ACTL_HOME"]).is_relative_to(tmp_path)
    assert os.environ["ACTL_HOST_NAME"] == "box1"
    assert "ACTL_SECRET" not in os.environ
    assert subprocess.run(["ssh"], capture_output=True).returncode == 97
    with pytest.raises(OSError, match="resolve"):
        socket.getaddrinfo("example.com", 443)

def test_marked(tmux_socket, request):
    assert request.node.get_closest_marker("real_tmux")
"""


def test_a_plugin_conftest_gets_the_same_isolation(tmp_path: Path) -> None:
    tree = tmp_path / "plugin"
    tree.mkdir()
    (tree / "conftest.py").write_text('pytest_plugins = ["agentctl_core.testing.isolation"]\n')
    (tree / "test_p.py").write_text(PLUGIN_TEST)
    env = {**os.environ, "ACTL_SECRET": "x"}
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--strict-markers", "."],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=100,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "passed" in result.stdout


LEAK = """
import json, os, subprocess, sys
from pathlib import Path
from agentctl_core.testing import require_home
require_home()
home = Path(os.environ["ACTL_HOME"])
(home / "state").mkdir(parents=True)
(home / "state" / "instance.json").write_text(json.dumps({"id": sys.argv[1]}))
sock = Path(f"/tmp/actl-{os.getuid()}/{sys.argv[1]}.sock")
sock.parent.mkdir(mode=0o700, exist_ok=True)
subprocess.run([sys.argv[2], "-S", str(sock), "new-session", "-d", "sleep 300"], check=True)
print(sock, flush=True)
raise SystemExit("the test failed")
"""


def _runs(tmux: str, sock: str) -> bool:
    done = subprocess.run([tmux, "-S", sock, "ls"], capture_output=True, check=False)
    return done.returncode == 0


def test_a_failed_run_leaves_no_tmux_server(real_tmux_bin: str) -> None:
    ident = f"t{secrets.token_hex(6)}"
    env = {**os.environ, "PATH": f"{Path(real_tmux_bin).parent}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(
        [sys.executable, "-c", LEAK, ident, real_tmux_bin],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert "the test failed" in done.stderr
    sock = done.stdout.strip()
    assert sock.endswith(f"{ident}.sock")
    assert not Path(sock).exists() and not _runs(real_tmux_bin, sock)


HANGS = """
import subprocess, time
pytest_plugins = ["agentctl_core.testing.isolation"]
def test_hangs(tmux_socket, real_tmux_bin):
    command = [real_tmux_bin, "-S", str(tmux_socket), "new-session", "-d", "sleep 300"]
    subprocess.run(command, check=True)
    with open("started", "w") as out:
        out.write(str(tmux_socket))
    while True:
        try:
            time.sleep(300)
        except Exception:
            pass
"""


def test_a_terminated_run_cleans_up(real_tmux_bin: str, tmp_path: Path) -> None:
    from agentctl_core.testing.tmux import wait_for

    (tmp_path / "test_it.py").write_text(HANGS)
    env = {**os.environ, "PATH": f"{Path(real_tmux_bin).parent}{os.pathsep}{os.environ['PATH']}"}
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_it.py"]
    run = subprocess.Popen(command, cwd=tmp_path, env=env, stdout=subprocess.DEVNULL)
    started = tmp_path / "started"
    try:
        sock = wait_for(lambda: started.exists() and started.read_text(), timeout=30)
        assert _runs(real_tmux_bin, sock)
        run.send_signal(signal.SIGTERM)
        assert run.wait(30) == 2  # interrupted, not passed
        assert not _runs(real_tmux_bin, sock)
    finally:
        run.kill()


_SEEN: list[object] = []


@pytest.mark.parametrize("turn", [1, 2])
def test_each_test_has_a_record_context_of_its_own(turn: int) -> None:
    from agentctl_core.agents import records

    context = records.context()
    assert context.paths.state_dir.is_relative_to(Path(os.environ["ACTL_HOME"]))
    assert context not in _SEEN
    _SEEN.append(context)


def test_a_record_context_given_to_use_stays() -> None:
    from agentctl_core.agents import records

    mine = records.context()
    restore = records.use(mine)
    records.use(replaced := records.Context(**vars(mine)))
    records.forget()
    assert records.context() is replaced
    restore()
