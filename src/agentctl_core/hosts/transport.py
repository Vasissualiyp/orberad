"""Run a program on another machine, bounded in time and in the memory its output takes."""

from __future__ import annotations

import contextlib
import os
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import IO, Any

from agentctl_core.hosts.inventory import SSH_DESTINATION, HostConf
from agentctl_core.kernel.errors import Refused

OUT_MAX = 8 * 1024 * 1024
ERR_MAX = 64 * 1024
_SAFE = ("BatchMode=yes", "ConnectTimeout=5", "ServerAliveInterval=5", "ServerAliveCountMax=2")
SSH_OPTIONS = ("-T", "-x", "-a", *(w for o in (*_SAFE, "LogLevel=ERROR") for w in ("-o", o)))


def _drain(stream: IO[bytes], into: bytearray, most: int) -> None:
    """Read to the end, keeping the first `most` bytes: a hostile host cannot fill our memory."""
    while chunk := stream.read1(65536):  # type: ignore[attr-defined]
        into += chunk[: max(0, most - len(into))]


def _feed(stream: IO[bytes], data: bytes) -> None:
    with contextlib.suppress(OSError):  # the program does not want all of it
        stream.write(data)
        stream.close()


def run_bounded(
    argv: Sequence[str],
    *,
    input: bytes | None = None,
    timeout: float = 20.0,
    env: Mapping[str, str] | None = None,
) -> tuple[int, bytes, bytes]:
    """(return code, stdout, stderr). On time-out the whole process group is killed and the code
    is 255; a program that is not there gives 127."""
    try:
        process = subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=None if env is None else dict(env),
        )
    except FileNotFoundError:
        return 127, b"", f"{argv[0]}: not found".encode()
    except OSError as error:
        return 126, b"", f"{argv[0]}: {error.strerror}".encode()
    out, err = bytearray(), bytearray()
    jobs = [(_drain, process.stdout, out, OUT_MAX), (_drain, process.stderr, err, ERR_MAX)]
    if input is not None:
        jobs.append((_feed, process.stdin, input))
    threads = [threading.Thread(target=job[0], args=job[1:], daemon=True) for job in jobs]
    deadline = time.monotonic() + timeout
    try:
        for thread in threads:
            thread.start()
        for thread in threads:  # a child of the program may hold the pipes after it ends
            thread.join(max(0.0, deadline - time.monotonic()))
        code = process.wait(max(0.0, deadline - time.monotonic()))
        if any(thread.is_alive() for thread in threads):
            raise subprocess.TimeoutExpired(argv, timeout)
    except subprocess.TimeoutExpired:
        _abandon(process)
        return 255, b"", f"timed out after {timeout:g} s".encode()
    except BaseException:
        _abandon(process)
        raise
    return code, bytes(out), bytes(err)


def _abandon(process: subprocess.Popen[bytes]) -> None:
    """Kill the group and do not wait: a child may sit in uninterruptible I/O for long."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    threading.Thread(target=process.wait, daemon=True).start()


class Ssh:
    id = "ssh"

    def __init__(self, ssh_bin: str | None = None) -> None:
        self.ssh_bin = ssh_bin  # None: ACTL_SSH_BIN, else "ssh", read at each run

    def argv(self, host: HostConf, remote: Sequence[str]) -> list[str]:
        """The remote command is one string with every word quoted: the only way data reaches the
        other side's shell. Users, ports, keys and jump hosts belong in the ssh configuration."""
        if not SSH_DESTINATION.fullmatch(host.ssh):
            text = f"{host.name}: not an ssh destination"
            raise Refused("host_down", text, host=host.name, status="config")
        program = self.ssh_bin or os.environ.get("ACTL_SSH_BIN") or "ssh"
        return [program, *SSH_OPTIONS, "--", host.ssh, " ".join(map(shlex.quote, remote))]

    def terminal(self, host: HostConf, remote: Sequence[str]) -> list[str]:
        """The command that runs `remote`, or a login shell, on the host with an interactive
        terminal; under a terminal name every machine knows, not the caller's own."""
        program, *_, dashes, destination, command = self.argv(host, remote)
        argv = ["env", "TERM=xterm-256color", program, "-t", dashes, destination]
        return [*argv, command] if remote else argv

    def run(
        self, host: HostConf, argv: list[str], *, input: bytes | None = None, timeout: float = 20.0
    ) -> tuple[int, bytes, bytes]:
        return run_bounded(self.argv(host, argv), input=input, timeout=timeout)


SSH = Ssh()
_installed: dict[str, Any] = {}


def install(items: Iterable[Any]) -> None:
    """The `core.transports` items; "ssh" stays the built-in one unless a plugin replaces it."""
    _installed.clear()
    _installed.update({item.id: item for item in items})


def get(host: HostConf) -> Any:
    found = _installed.get(host.transport) or (SSH if host.transport == SSH.id else None)
    if found is None:
        text = f"{host.name}: unknown transport {host.transport!r}"
        raise Refused("host_down", text, host=host.name, status="config")
    return found
