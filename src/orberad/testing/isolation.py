"""Test isolation as a pytest plugin, for this repository and for every plugin's tests.

A conftest says ``pytest_plugins = ["orberad.testing.isolation"]`` and gets:

- for each test its own ORBERAD_HOME, HOME and XDG roots under tmp_path, ORBERAD_HOST_NAME=box1,
  and no ORBERAD_*, TMUX or TMUX_PANE from the outside (the autouse fixture ``isolated``);
- a fresh ``agents.records.context()`` (one built from an earlier test's environment is dropped);
- failing stubs of ssh, tmux, tailscale, claude, codex, opencode and curl first on PATH
  (generated once per session), and ORBERAD_TMUX_BIN pointing at the tmux stub. A test that
  needs the real tmux uses the real_tmux_bin, tmux_socket or tmux_server fixture (marked
  real_tmux automatically);
- sockets that connect only to loopback addresses and unix sockets, and name lookups only
  for loopback names;
- tmux servers started on this test's instance socket or tmux_socket killed after the test, and
  those of other homes that the helpers used at the end of the run, also when it is terminated.
"""

from __future__ import annotations

import ipaddress
import os
import secrets
import shutil
import signal
import socket
import sys
import threading
from pathlib import Path

import pytest

from orberad.testing import end_tmux, kill_tmux

STUB_TOOLS = ("ssh", "tmux", "tailscale", "claude", "codex", "opencode", "curl")
STUB_EXIT = 97
STUB_SCRIPT = (
    "#!/bin/sh\n"
    'echo "$(basename "$0"): blocked in tests (see orberad.testing.isolation)" >&2\n'
    f"exit {STUB_EXIT}\n"
)
REAL_TMUX = shutil.which("tmux")
TMUX_FIXTURES = {"real_tmux_bin", "tmux_socket", "tmux_server"}


class BlockedNetwork(OSError):
    pass


def _loopback(host: object) -> bool:
    if isinstance(host, bytes):
        host = host.decode(errors="replace")
    if not isinstance(host, str):
        return False
    if host in {"localhost", "localhost.localdomain"}:
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _check_address(sock: socket.socket, address: object) -> None:
    if sock.family == getattr(socket, "AF_UNIX", None):
        return
    host = address[0] if isinstance(address, tuple) and address else address
    if not _loopback(host):
        raise BlockedNetwork(f"tests may only connect to loopback, not {address!r}")


_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_sendto = socket.socket.sendto
_real_getaddrinfo = socket.getaddrinfo


def _guard_connect(self, address):
    _check_address(self, address)
    return _real_connect(self, address)


def _guard_connect_ex(self, address):
    _check_address(self, address)
    return _real_connect_ex(self, address)


def _guard_sendto(self, data, *args):
    _check_address(self, args[-1])
    return _real_sendto(self, data, *args)


def _guard_getaddrinfo(host, *args, **kwargs):
    if host is not None and not _loopback(host):
        raise BlockedNetwork(f"tests may not resolve {host!r}")
    return _real_getaddrinfo(host, *args, **kwargs)


def write_stubs(directory: Path) -> Path:
    """Write the failing stubs into ``directory`` (created if missing) and return it."""
    directory.mkdir(parents=True, exist_ok=True)
    for tool in STUB_TOOLS:
        path = directory / tool
        path.write_text(STUB_SCRIPT, encoding="utf-8")
        path.chmod(0o755)
    return directory


def _terminated(_signal: int, _frame: object) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_DFL)  # a second one ends the run at once
    raise KeyboardInterrupt("terminated")  # no `except Exception` keeps it; the fixtures clean up


def pytest_configure(config: pytest.Config) -> None:
    main = threading.current_thread() is threading.main_thread()
    if main and signal.getsignal(signal.SIGTERM) is signal.SIG_DFL:
        signal.signal(signal.SIGTERM, _terminated)
    config.addinivalue_line(
        "markers",
        "real_tmux: needs the real tmux binary (uses the tmux_socket / tmux_server fixtures)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if TMUX_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.real_tmux)


@pytest.fixture(autouse=True, scope="session")
def _block_network():
    socket.socket.connect = _guard_connect
    socket.socket.connect_ex = _guard_connect_ex
    socket.socket.sendto = _guard_sendto
    socket.getaddrinfo = _guard_getaddrinfo
    yield
    socket.socket.connect = _real_connect
    socket.socket.connect_ex = _real_connect_ex
    socket.socket.sendto = _real_sendto
    socket.getaddrinfo = _real_getaddrinfo


@pytest.fixture(scope="session")
def orberad_stubs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The directory of the failing stubs, first on PATH in every test."""
    return write_stubs(tmp_path_factory.mktemp("stubs") / "bin")


def _forget_records() -> None:
    """The cached `agents.records.context()` points at the first home it was built in."""
    records = sys.modules.get("orberad.agents.records")
    if records is not None:
        records.forget()


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, orberad_stubs: Path):
    for name in list(os.environ):
        if name.startswith("ORBERAD_"):
            monkeypatch.delenv(name)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    orberad_home = tmp_path / "orberad"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ORBERAD_HOME", str(orberad_home))
    monkeypatch.setenv("ORBERAD_HOST_NAME", "box1")
    monkeypatch.setenv("ORBERAD_TMUX_BIN", str(orberad_stubs / "tmux"))
    for key in ("CONFIG", "DATA", "STATE", "CACHE"):
        monkeypatch.setenv(f"XDG_{key}_HOME", str(tmp_path / "xdg" / key.lower()))
    monkeypatch.setenv("PATH", f"{orberad_stubs}{os.pathsep}{os.environ.get('PATH', '')}")
    _forget_records()
    yield orberad_home
    _forget_records()
    end_tmux(orberad_home, REAL_TMUX)


@pytest.fixture
def real_tmux_bin(monkeypatch: pytest.MonkeyPatch) -> str:
    if REAL_TMUX is None:
        pytest.skip("tmux is not installed")
    monkeypatch.setenv("ORBERAD_TMUX_BIN", REAL_TMUX)
    return REAL_TMUX


@pytest.fixture
def tmux_socket(real_tmux_bin: str):
    directory = Path(f"/tmp/orberad-test-{os.getuid()}")  # noqa: S108 - socket paths stay short
    directory.mkdir(mode=0o700, exist_ok=True)
    sock = directory / f"{secrets.token_hex(4)}.sock"
    yield sock
    kill_tmux(sock, REAL_TMUX)


@pytest.fixture
def tmux_server(tmux_socket: Path, real_tmux_bin: str):
    from orberad.tmux import TmuxServer

    return TmuxServer(tmux_socket, tmux_bin=real_tmux_bin)
