import os
import time
from dataclasses import replace
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import agentless, transport
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.errors import Refused, TmuxError
from agentctl_core.model import ids
from agentctl_core.model.types import STATES
from agentctl_core.testing.agents import make_context

BOX3 = HostConf("box3", ssh="box3", mode="agentless")


class Transport:
    id = "ssh"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.answer = (0, b"", b"")

    def run(self, host, argv, *, input=None, timeout=20.0):
        self.calls.append(argv)
        return self.answer


@pytest.fixture(autouse=True)
def context(tmp_path: Path):
    restore = records.use(make_context(tmp_path))
    yield
    restore()


@pytest.fixture
def remote():
    fake = Transport()
    transport.install([fake])
    yield fake
    transport.install([])


def test_panes_parsed_and_hostile_lines_skipped(remote) -> None:
    lines = [
        "%3\tmain\t0\tvim\t/srv/app\t41",
        "%x\tmain\t0\tvim\t/srv\t1",
        "%1234567890\tm\t0\tsh\t/\t1",
        "too\tfew",
        "%4\t" + "s" * 900 + "\t1\tsh\t/a\x1bb\t42",
    ]
    remote.answer = (0, "\n".join(lines).encode() + b"\n", b"")
    first, second = agentless.panes(BOX3)
    assert (first.key, first.host, first.kind, first.state) == ("tmux-3", "box3", "tmux", "idle")
    assert (first.cwd, first.name) == ("/srv/app", "main:0")
    assert first.x == {"agentless": True, "pane": "%3", "command": "vim"}
    assert ids.valid_key(first.key) and first.state in STATES and first.state_since
    assert second.name == "s" * 200 + ":1"
    assert remote.calls[0] == ["tmux", "-u", "list-panes", "-a", "-F", agentless.FORMAT]
    remote.answer = (0, ("%1\ta\t0\tsh\t/\t1\n" * 700).encode(), b"")
    assert len(agentless.panes(BOX3)) == 500


def test_no_server_is_no_panes_and_failures_are_errors(remote) -> None:
    remote.answer = (1, b"", b"no server running on /tmp/x\n")
    assert agentless.panes(BOX3) == []
    remote.answer = (127, b"", b"sh: tmux: not found\n")
    with pytest.raises(TmuxError, match="not found"):
        agentless.panes(BOX3)
    remote.answer = (255, b"", b"ssh: connect refused\n")
    with pytest.raises(Refused) as refused:
        agentless.panes(BOX3)
    assert refused.value.extra == {"host": "box3", "status": "unreachable"}


def test_capture_args(remote) -> None:
    remote.answer = (0, b"one\ntwo\n\n\n", b"")
    pane = agentless.capture(BOX3, "%3", lines=9999, ansi=True)
    assert (pane.text, pane.ansi, pane.pane_id) == ("one\ntwo", True, "%3")
    assert remote.calls[-1][2:] == ["capture-pane", "-p", "-J", "-t", "%3", "-S", "-2000", "-e"]
    agentless.capture(BOX3, "%3", lines=0)
    assert remote.calls[-1][-2:] == ["-S", "-1"]


def test_send_literal_then_enter(remote) -> None:
    agentless.send(BOX3, "%3", "-t x; Enter;")
    assert remote.calls == [
        ["tmux", "-u", "send-keys", "-t", "%3", "-l", "--", r"-t x; Enter\;"],
        ["tmux", "-u", "send-keys", "-t", "%3", "Enter"],
    ]
    remote.calls.clear()
    agentless.send(BOX3, "%3", "a\x1b[201~b", enter=False)
    assert [c[-1] for c in remote.calls] == ["a[201~b"]


def test_send_refuses_nul_and_long_text(remote) -> None:
    for text in ("a\0b", "x" * (agentless.TEXT_MAX + 1), "  "):
        with pytest.raises(Refused) as refused:
            agentless.send(BOX3, "%3", text)
        assert refused.value.code == "bad_request"
    assert remote.calls == []


@pytest.mark.parametrize("pane", ["", "3", "%", "%3;x", "%3\n", "%1234567890", "main:0", "%١"])
def test_bad_pane_id_refused(remote, pane) -> None:
    with pytest.raises(Refused):
        agentless.send(BOX3, pane, "x")
    with pytest.raises(Refused):
        agentless.capture(BOX3, pane)
    assert remote.calls == []


def test_tmux_socket_passed(remote) -> None:
    agentless.panes(replace(BOX3, tmux_socket="/tmp/other.sock"))
    assert remote.calls[0][:4] == ["tmux", "-S", "/tmp/other.sock", "-u"]


class Here(Transport):
    """Runs on this machine, as a remote shell without a locale would."""

    def run(self, host, argv, *, input=None, timeout=20.0):
        env = {"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"], "LANG": "C", "LC_ALL": "C"}
        return transport.run_bounded([self.tmux, *argv[1:]], timeout=timeout, env=env)


def test_real_tmux_lists_types_and_captures(tmux_server, tmp_path: Path) -> None:
    pane = tmux_server.new_window("s", str(tmp_path), ["sh", "-c", "exec cat"], env={}, name="n")
    here = Here()
    here.tmux = tmux_server.tmux_bin
    transport.install([here])
    try:
        conf = replace(BOX3, tmux_socket=str(tmux_server.socket))
        (found,) = agentless.panes(conf)
        assert (found.name, found.cwd) == ("s:0", str(tmp_path))
        agentless.send(conf, pane.pane_id, "héllo; $(x);")
        deadline = time.monotonic() + 10
        while "héllo; $(x);" not in agentless.capture(conf, pane.pane_id).text:
            assert time.monotonic() < deadline
            time.sleep(0.02)
    finally:
        transport.install([])
