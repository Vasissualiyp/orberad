"""`orberad web restart`, the server's SIGUSR1 and safe mode, with real processes; and the parts of
web.restart that need no server."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from orberad.kernel.errors import Refused
from orberad.kernel.paths import Paths
from orberad.plugins import trial
from orberad.testing import web as web_testing
from orberad.testing.plugins import home_with, make_tree
from orberad.web import restart

pytestmark = pytest.mark.integration

CONFIG_SETUP = '[web]\npublic_url = "https://agents.example.com"\n'


def _web(paths: Paths | None = None) -> dict:
    return json.loads(((paths or Paths.from_env()).state_dir / "web.json").read_text())


def _orberad(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-P", "-c", web_testing.PERSON, *args],
        env={**os.environ, **env},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _until(found, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not found():
        assert time.monotonic() < deadline, "it did not happen"
        time.sleep(0.05)


def _add(tree: Path) -> None:
    home_with(tree, Path(os.environ["ORBERAD_HOME"]))


def test_sigusr1_brings_the_server_back_in_the_same_process_without_a_new_code() -> None:
    with web_testing.ServerProcess("--fixture", "--pair") as server:
        first = _web()
        assert server.line["pair"] and first["safe"] is False and first["plugins"] == {}
        session = web_testing.pair(server.url, server.pair_link)
        server.process.send_signal(signal.SIGUSR1)
        _until(lambda: len(server.out) > 1)
        second = _web()
        assert server.process.poll() is None
        assert second["pid"] == first["pid"] == server.process.pid
        assert second["epoch"] != first["epoch"]
        assert json.loads(server.out[1])["pair"] is None  # --pair and the fixture's code gone
        argv = Path(f"/proc/{server.process.pid}/cmdline").read_bytes().split(b"\0")
        assert b"--pair" not in argv and b"--fixture" in argv
        assert session.get("/api/session").status == 200  # the device stays signed in
        assert server.stop() == 0
    assert not (Paths.from_env().state_dir / "web-start.json").exists()


@pytest.fixture
def hang_up_by_default():
    """A test run under nohup would hand its server an ignored SIGHUP."""
    before = signal.signal(signal.SIGHUP, signal.SIG_DFL)
    yield
    signal.signal(signal.SIGHUP, before)


def test_sighup_still_ends_the_server(hang_up_by_default: None) -> None:
    """What a closed terminal sends: the server must not live on as an orphan with the port."""
    with web_testing.ServerProcess("--fixture") as server:
        server.process.send_signal(signal.SIGHUP)
        assert server.wait(20) == -signal.SIGHUP
        assert len(server.out) == 1  # no second banner: nothing came back
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1", server.port)) != 0


def test_restart_loads_a_new_plugin_and_breaking_a_loaded_one_leaves_the_server(
    tmp_path: Path,
) -> None:
    with web_testing.ServerProcess("--fixture") as server:
        first = _web()
        good = make_tree(tmp_path / "good", "good")
        _add(good)
        done = _orberad("web", "restart", "--json")
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout) == {
            "url": server.url,
            "pid": server.process.pid,
            "safe": False,
            "safe_reason": "",
        }
        second = _web()
        assert second["epoch"] != first["epoch"] and set(second["plugins"]) == {"good"}

        raising = (
            "class Plugin:\n    id = owner = '{}'\n\n"
            "    def register(self, api):\n        raise ValueError('no lamps')\n"
        )
        # One that never loaded stops nothing: the server does without it.
        bad = make_tree(tmp_path / "bad", "bad", body=raising.format("bad"))
        home_with([good, bad], Paths.from_env().home)
        done = _orberad("web", "restart")
        assert done.returncode == 0, done.stderr
        third = _web()
        assert third["epoch"] != second["epoch"]
        # and it stays so although it fails again
        assert _orberad("web", "restart").returncode == 0
        third = _web()

        # One that runs now and would not load any more does.
        (good / "src" / "orberad_good" / "plugin.py").write_text(raising.format("good"))
        refused = _orberad("web", "restart")
        assert refused.returncode == 3, refused.stderr
        assert "good will not load: no lamps" in refused.stderr
        assert "was not restarted" in refused.stderr
        assert server.process.poll() is None and _web()["epoch"] == third["epoch"]

        skipped = _orberad("web", "restart", "--no-trial")
        assert skipped.returncode == 0, skipped.stderr
        assert skipped.stdout == f"restarted: {server.url}\n"
        assert _web()["epoch"] != third["epoch"]


SAMPLES = Path(__file__).resolve().parents[1] / "plugins_samples"


@pytest.mark.parametrize(
    ("sample", "said"),
    [("exits", "plugin exits stopped the process: exit 9"), ("hang", "did not finish loading")],
)
def test_restart_names_a_plugin_that_would_end_or_hang_every_command(
    tmp_path: Path, sample: str, said: str
) -> None:
    """`web restart` boots no plugin itself: its trial names the one at fault."""
    with web_testing.ServerProcess("--fixture") as server:
        first = _web()
        tree = tmp_path / sample
        shutil.copytree(SAMPLES / sample, tree)
        paths = Paths.from_env()
        home_with(tree, paths.home)
        (paths.config_d / "20-trial.toml").write_text("[plugins]\ntrial_timeout_s = 3\n")
        refused = _orberad("web", "restart")
        assert refused.returncode == 3, refused.stderr
        assert said in refused.stderr and "was not restarted" in refused.stderr
        assert f"orberad plugin disable {sample}" in refused.stderr
        assert server.process.poll() is None and _web()["epoch"] == first["epoch"]


def test_a_plugin_that_kills_the_server_is_left_out_at_the_next_start(tmp_path: Path) -> None:
    _add(make_tree(tmp_path / "exiter", "exiter", body="import os\n\nos._exit(9)\n"))
    paths = Paths.from_env()
    died = web_testing.ServerProcess("--fixture", wait=False)
    assert died.wait(30) == 9, died.logs
    marker = json.loads((paths.state_dir / "web-start.json").read_text())
    assert marker["phase"] == "loading"

    with web_testing.ServerProcess("--fixture") as server:
        found = _web()
        assert found["safe"] is True and found["plugins"] == {}
        assert found["safe_reason"].startswith(
            "the last start of the server stopped while loading plugins (at "
        )
        assert server.process.poll() is None
    assert not (paths.state_dir / "web-start.json").exists()


def _moody(root: Path) -> Path:
    """A plugin that, in the server only, sleeps (file "slow") or ends the process ("exit")."""
    body = (
        "import os, sys, time\n\n"
        "home = os.environ['ORBERAD_HOME']\n"
        "if 'serve' in sys.orig_argv and os.path.exists(home + '/slow'):\n"
        "    time.sleep(2)\n"
        "if 'serve' in sys.orig_argv and os.path.exists(home + '/exit'):\n"
        "    os._exit(9)\n\n\n"
        "class Plugin:\n    id = owner = 'moody'\n\n"
        "    def register(self, api):\n        pass\n"
    )
    return make_tree(root, "moody", body=body)


def test_a_second_restart_while_the_first_loads_is_dropped(tmp_path: Path) -> None:
    _add(_moody(tmp_path / "moody"))
    paths = Paths.from_env()
    with web_testing.ServerProcess("--fixture") as server:
        first = _web()
        (paths.home / "slow").touch()
        server.process.send_signal(signal.SIGUSR1)
        _until(lambda: not (paths.state_dir / "web.json").exists())
        time.sleep(0.3)  # the new process loads the slow plugin
        server.process.send_signal(signal.SIGUSR1)  # by default it would end the process
        _until(lambda: len(server.out) > 1)
        assert server.process.poll() is None
        assert _web()["epoch"] != first["epoch"]


def test_sigterm_during_a_restart_ends_the_server(tmp_path: Path) -> None:
    _add(_moody(tmp_path / "moody"))
    with web_testing.ServerProcess("--fixture") as server:
        (Paths.from_env().home / "slow").touch()
        server.process.send_signal(signal.SIGUSR1)
        server.process.send_signal(signal.SIGTERM)
        assert server.wait(20) in (0, -signal.SIGTERM), server.logs


def test_restart_says_when_the_server_died_while_loading(tmp_path: Path) -> None:
    _add(_moody(tmp_path / "moody"))
    paths = Paths.from_env()
    with web_testing.ServerProcess("--fixture") as server:
        (paths.home / "exit").touch()
        done = _orberad("web", "restart", "--no-trial")
        assert server.wait(20) == 9
    assert done.returncode == 1
    assert done.stderr == f"orberad: {restart._DIED}\n"
    assert "safe mode" in restart._DIED


def test_a_refused_start_is_no_crash() -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text('[[web.listen]]\naddress = "192.0.2.10:8790"\n')
    server = web_testing.ServerProcess(wait=False)
    assert server.wait(20) == 2
    assert not (paths.state_dir / "web-start.json").exists()


def test_a_server_in_setup_mode_does_not_restart() -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text(CONFIG_SETUP)
    with web_testing.ServerProcess("--setup") as server:
        first = _web()
        assert server.line["setup"] and first["setup"] is True
        refused = _orberad("web", "restart")
        assert refused.returncode == 2 and "finish the setup first" in refused.stderr
        server.process.send_signal(signal.SIGUSR1)  # by hand: ignored, and the server lives
        _until(lambda: "finish the setup first" in server.stderr)
        assert server.process.poll() is None and _web()["epoch"] == first["epoch"]


# -- web.restart by itself -------------------------------------------------------------------


@pytest.fixture
def bystander():
    """A process that SIGUSR1 would end."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield process
    process.kill()
    process.wait()


@contextlib.contextmanager
def _server_of(pid: int, **fields: object):
    """web.json of a server with that pid, and its lock held."""
    paths = Paths.from_env()
    paths.ensure()
    state = {"pid": pid, "epoch": "one", "urls": ["http://127.0.0.1:1/"], **fields}
    (paths.state_dir / "web.json").write_text(json.dumps(state))
    with (paths.state_dir / "web.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield paths


def _args(**given: object) -> SimpleNamespace:
    return SimpleNamespace(**{"json": False, "no_trial": True, "timeout": 0.3, **given})


def test_a_server_that_is_still_loading_is_named(
    bystander: subprocess.Popen, capsys: pytest.CaptureFixture
) -> None:
    marker = {"pid": bystander.pid, "phase": "loading", "started": "x", "safe": False}
    with _server_of(bystander.pid) as paths:
        (paths.state_dir / "web.json").unlink()  # a server writes it once it serves
        (paths.state_dir / "web-start.json").write_text(json.dumps(marker))
        assert restart.cli(_args(json=True), sys.stdout) == 3
    said = json.loads(capsys.readouterr().err)
    assert said["code"] == "not_running"
    assert said["error"].startswith(f"the server (pid {bystander.pid}) is still loading plugins")
    assert bystander.poll() is None


def test_without_a_server_restart_says_so() -> None:
    done = _orberad("web", "restart", "--json")
    assert done.returncode == 3
    assert json.loads(done.stderr) == {"error": "no server runs", "code": "not_running"}


def test_the_file_of_a_killed_server_signals_nobody(bystander: subprocess.Popen) -> None:
    paths = Paths.from_env()
    paths.ensure()
    (paths.state_dir / "web.json").write_text(json.dumps({"pid": bystander.pid, "epoch": "one"}))
    (paths.state_dir / "web.lock").touch()
    done = _orberad("web", "restart", "--no-trial")
    assert done.returncode == 3 and "no server runs" in done.stderr
    assert bystander.poll() is None


def test_an_agent_cannot_restart_the_server(bystander: subprocess.Popen) -> None:
    with _server_of(bystander.pid):
        done = _orberad("web", "restart", "--no-trial", ORBERAD_AGENT="k1")
    assert done.returncode == 3 and "an agent cannot do this" in done.stderr
    assert bystander.poll() is None


def test_a_failing_trial_sends_no_signal(
    bystander: subprocess.Popen, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trial, "run", lambda paths, **how: {"ok": False, "reason": "bad failed: x"})
    with _server_of(bystander.pid) as paths:
        with pytest.raises(Refused, match="bad failed: x; the server was not restarted") as raised:
            restart.cli(_args(no_trial=False), sys.stdout)
        assert raised.value.code == "trial_failed"
        monkeypatch.setattr(signal, "getsignal", lambda number: print)
        with pytest.raises(Refused, match="bad failed"):
            restart.from_web(paths)
    assert bystander.poll() is None


def test_a_server_that_does_not_come_back(capsys: pytest.CaptureFixture) -> None:
    deaf = (
        "import signal, time; signal.signal(signal.SIGUSR1, signal.SIG_IGN); "
        "print(flush=True); time.sleep(60)"
    )
    process = subprocess.Popen([sys.executable, "-c", deaf], stdout=subprocess.PIPE)
    try:
        process.stdout.readline()
        with _server_of(process.pid):
            assert restart.cli(_args(), sys.stdout) == 1
    finally:
        process.kill()
        process.wait()
        process.stdout.close()
    assert capsys.readouterr().err == (
        f"orberad: the server did not come back; stop it (kill {process.pid}) and start it again: "
        "it will start in safe mode\n"
    )


def test_from_web_needs_the_handler_and_refuses_setup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = []
    monkeypatch.setattr(os, "kill", lambda pid, number: sent.append((pid, number)))
    monkeypatch.setattr(trial, "run", lambda paths, **how: {"ok": True})
    paths = Paths.from_env()
    paths.ensure()
    monkeypatch.setattr(signal, "getsignal", lambda number: signal.SIG_DFL)
    with pytest.raises(Refused, match="cannot restart itself"):
        restart.from_web(paths)
    monkeypatch.setattr(signal, "getsignal", lambda number: print)
    (paths.state_dir / "web.json").write_text('{"setup": true}')
    with pytest.raises(Refused, match="finish the setup first"):
        restart.from_web(paths)
    assert sent == []
    (paths.state_dir / "web.json").write_text("{}")
    assert restart.from_web(paths) == {}
    assert sent == [(os.getpid(), signal.SIGUSR1)]


@pytest.fixture
def usr1_kept():
    before = signal.getsignal(signal.SIGUSR1)
    yield
    signal.signal(signal.SIGUSR1, before)


def test_the_exec_keeps_the_command_line_but_for_pair(
    monkeypatch: pytest.MonkeyPatch, usr1_kept: None
) -> None:
    ran = []
    monkeypatch.setattr(os, "execv", lambda program, argv: ran.append((program, argv)))
    monkeypatch.setattr(sys, "orig_argv", ["python", "orberad", "web", "serve", "--pair", "--json"])
    monkeypatch.setenv("ORBERAD_RESTARTED", "1")
    assert not restart.restarted()  # another process's mark
    restart.exec_self()
    assert ran == [(sys.executable, ["python", "orberad", "web", "serve", "--json"])]
    assert restart.restarted()
    # ignored until the new server holds it: an ignored signal survives exec, a handler does not
    assert signal.getsignal(signal.SIGUSR1) == signal.SIG_IGN
    restart.hold()
    os.kill(os.getpid(), signal.SIGUSR1)  # dropped, and this process lives
    assert signal.getsignal(signal.SIGUSR1) not in (signal.SIG_IGN, signal.SIG_DFL)


@pytest.mark.parametrize("stop_first", [False, True])
def test_a_stop_cancels_a_restart(monkeypatch: pytest.MonkeyPatch, stop_first: bool) -> None:
    """Two threads may handle the signals, so they can come in either order."""
    monkeypatch.setattr(restart, "_asked", type(restart._asked)())
    monkeypatch.setattr(restart, "_stopped", type(restart._stopped)())
    handlers = [restart.request_and(lambda: None), restart.stop_and(lambda: None)]
    for handler in reversed(handlers) if stop_first else handlers:
        handler()
    assert not restart.requested()


def test_a_server_that_died_while_loading_is_not_told_to_be_killed(
    bystander: subprocess.Popen,
) -> None:
    paths = Paths.from_env()
    paths.ensure()
    bystander.kill()
    bystander.wait()
    marker = {"pid": bystander.pid, "phase": "loading", "started": "x", "safe": False}
    (paths.state_dir / "web-start.json").write_text(json.dumps(marker))
    assert restart._not_back(paths, bystander.pid) == restart._DIED
    marker["phase"] = "up"
    (paths.state_dir / "web-start.json").write_text(json.dumps(marker))
    assert restart._not_back(paths, bystander.pid).startswith("the server stopped while starting")


def test_the_signal_handler_notes_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restart, "_asked", type(restart._asked)())
    monkeypatch.setattr(restart, "_stopped", type(restart._stopped)())
    called = []
    handler = restart.request_and(lambda: called.append(restart.requested()))
    assert not restart.requested()
    handler()
    assert called == [True] and restart.requested()
