import os
import shlex
import sys
import time
from pathlib import Path

import pytest

from agentctl_core.hosts import transport
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.errors import Refused

BOX2 = HostConf("box2", ssh="alice@box2")


def test_run_bounded_returns_output() -> None:
    code, out, err = transport.run_bounded(
        ["sh", "-c", "cat; echo no >&2; exit 3"], input=b"in", env=dict(os.environ)
    )
    assert (code, out, err) == (3, b"in", b"no\n")


def alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def test_run_bounded_kills_the_process_group_on_timeout(tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"
    script = f"sleep 30 & echo $! > {shlex.quote(str(pidfile))}; sleep 30"
    code, out, err = transport.run_bounded(["sh", "-c", script], timeout=0.5)
    assert (code, out, err) == (255, b"", b"timed out after 0.5 s")
    child = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while alive(child):
        assert time.monotonic() < deadline, "the child of the child is still running"
        time.sleep(0.02)


def test_missing_program_is_127() -> None:
    assert transport.run_bounded(["actl-no-such-program"]) == (
        127,
        b"",
        b"actl-no-such-program: not found",
    )


def test_output_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport, "OUT_MAX", 10)
    monkeypatch.setattr(transport, "ERR_MAX", 4)
    code = "import sys; sys.stdout.write('o' * 100); sys.stderr.write('e' * 100)"
    assert transport.run_bounded([sys.executable, "-c", code]) == (0, b"o" * 10, b"eeee")


def test_reading_holds_no_more_than_the_caps_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    import tracemalloc

    monkeypatch.setattr(transport, "OUT_MAX", 1024 * 1024)
    code = "import sys; [sys.stdout.buffer.write(b'x' * 65536) for _ in range(512)]"  # 32 MiB
    tracemalloc.start()
    try:
        status, out, _ = transport.run_bounded([sys.executable, "-c", code], timeout=30)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert (status, len(out)) == (0, 1024 * 1024)
    assert peak < 8 * 1024 * 1024


HOSTILE = ["a b", "'", '"', "$(x)", "`x`", ";", "a\nb", "-x", ""]


def test_ssh_argv_quotes_every_remote_word() -> None:
    argv = transport.Ssh("ssh").argv(BOX2, HOSTILE)
    assert shlex.split(argv[-1]) == HOSTILE


def test_ssh_argv_has_batchmode_and_double_dash_before_destination() -> None:
    argv = transport.Ssh("my-ssh").argv(BOX2, ["true"])
    assert argv[0] == "my-ssh"
    assert "BatchMode=yes" in argv
    assert argv[-3:] == ["--", "alice@box2", "true"]


def test_ssh_terminal_is_interactive_and_quotes_every_remote_word() -> None:
    argv = transport.Ssh("my-ssh").terminal(BOX2, HOSTILE)
    start = ["env", "TERM=xterm-256color", "my-ssh", "-t", "--", "alice@box2"]
    assert argv[:-1] == start
    assert shlex.split(argv[-1]) == HOSTILE
    assert transport.Ssh("my-ssh").terminal(BOX2, []) == start  # a login shell


def test_ssh_program_comes_from_the_environment_at_each_run(monkeypatch) -> None:
    ssh = transport.Ssh()
    monkeypatch.setenv("ACTL_SSH_BIN", "one")
    assert ssh.argv(BOX2, ["true"])[0] == "one"
    monkeypatch.delenv("ACTL_SSH_BIN")
    assert ssh.argv(BOX2, ["true"])[0] == "ssh"


@pytest.mark.parametrize("value", ["-oProxyCommand=x", "a b", "", "a;b"])
def test_ssh_rechecks_destination(value: str) -> None:
    with pytest.raises(Refused) as refused:
        transport.SSH.argv(HostConf("box2", ssh=value), ["true"])
    assert refused.value.extra == {"host": "box2", "status": "config"}


@pytest.fixture
def plugins():
    yield transport.install
    transport.install([])


def test_unknown_transport_is_config_state(plugins) -> None:
    with pytest.raises(Refused) as refused:
        transport.get(HostConf("box2", transport="pigeon"))
    assert refused.value.code == "host_down"
    assert refused.value.extra["status"] == "config"


def test_plugin_transport_used_when_named(plugins) -> None:
    class Pigeon:
        id = "pigeon"

    pigeon = Pigeon()
    plugins([transport.SSH, pigeon])
    assert transport.get(HostConf("box2", transport="pigeon")) is pigeon
    assert transport.get(BOX2) is transport.SSH
    plugins([])
    assert transport.get(BOX2) is transport.SSH
