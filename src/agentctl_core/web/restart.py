"""Restart the web server: SIGUSR1, an ordinary stop, then the same command line again.

Plugins are loaded once per process, so this is how a change to them takes effect. The signal
is not SIGHUP: a closed terminal sends that one, and it has to end the server.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, NoReturn, TextIO

from agentctl_core.kernel import config
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import loader, status, trial

# Set to the own pid before exec. Children inherit it, but their pid is another.
_RESTARTED = "ACTL_RESTARTED"
_POLL_S = 0.1
_HANG = (
    "the server did not come back; stop it (kill {pid}) and start it again: "
    "it will start in safe mode"
)
_DIED = "the server stopped while loading plugins; its next start will be in safe mode"

_asked = threading.Event()
_stopped = threading.Event()  # wins over _asked, in whatever order the two signals come


def request_and(fn: Callable[[], None]) -> Callable[[], None]:
    """A signal handler that notes the request for a restart, then calls `fn`."""

    def ask() -> None:
        _asked.set()
        fn()

    return ask


def stop_and(fn: Callable[[], None]) -> Callable[[], None]:
    """A handler for SIGINT and SIGTERM: a stop asked for during a restart ends the server."""

    def stop() -> None:
        _stopped.set()
        fn()

    return stop


def requested() -> bool:
    return _asked.is_set() and not _stopped.is_set()


def hold() -> None:
    """While the event loop has no handler for SIGUSR1, a restart request is dropped: by default
    the signal would end the process."""
    signal.signal(signal.SIGUSR1, _dropped)


def _dropped(number: int, frame: object) -> None:
    pass


def restarted() -> bool:
    """Whether this process is a restarted server, which shows no new pairing code."""
    return os.environ.get(_RESTARTED) == str(os.getpid())


def exec_self() -> NoReturn:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(OSError, ValueError):  # the terminal may be gone
            stream.flush()
    os.environ[_RESTARTED] = str(os.getpid())
    # A handler does not survive exec but an ignored signal does, until serve() calls hold().
    signal.signal(signal.SIGUSR1, signal.SIG_IGN)
    argv = [arg for arg in sys.orig_argv if arg != "--pair"]
    os.execv(sys.executable, argv)  # noqa: S606 - this same program, without a shell


def cli(args: Any, out: TextIO) -> int:
    """`actl web restart`."""
    paths = Paths.from_env()
    server = _server(paths)
    if server is None:
        return _fail(args, _still_loading(paths) or "no server runs", "not_running", 3)
    _refuse_setup(server)
    if not args.no_trial:
        _trial(paths, server)
    pid = server["pid"]
    try:
        os.kill(pid, signal.SIGUSR1)
    except ProcessLookupError:
        return _not_running(args)
    found = _wait(paths, pid, server.get("epoch"), args.timeout)
    if found is None:
        return _fail(args, _not_back(paths, pid), "error", 1)
    url = (found.get("urls") or [""])[0]
    safe, why = bool(found.get("safe")), str(found.get("safe_reason") or "")
    if args.json:
        data = {"url": url, "pid": pid, "safe": safe, "safe_reason": why}
        print(json.dumps(data), file=out)
        return 0
    print(f"restarted: {url}", file=out)
    if safe:
        print(f"Safe mode: {why}. Plugins were not loaded.", file=out)
    return 0


def from_web(paths: Paths) -> dict:
    """The restart the server asks of itself; it stops and execs after this has returned."""
    server = JsonStore(paths.state_dir / "web.json").read()
    _refuse_setup(server)
    # Without a handler the signal would end the process instead.
    if signal.getsignal(signal.SIGUSR1) in (signal.SIG_DFL, signal.SIG_IGN, None):
        raise Refused("unsupported", "this server cannot restart itself")
    _trial(paths, server)
    os.kill(os.getpid(), signal.SIGUSR1)
    return {}


def _server(paths: Paths) -> dict | None:
    """web.json of the running server. A killed server leaves the file behind and its pid may
    be another program's by now, which SIGUSR1 would end: the lock must be held too."""
    if status.running_state(paths) is None or not _locked(paths):
        return None
    return JsonStore(paths.state_dir / "web.json").read()


def _locked(paths: Paths) -> bool:
    try:
        fd = os.open(paths.state_dir / "web.lock", os.O_RDONLY | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


def _refuse_setup(server: dict) -> None:
    if server.get("setup"):
        raise Refused("bad_request", "finish the setup first")


def _trial(paths: Paths, server: dict) -> None:
    """Refused when the trial boot hangs or ends the process, or when a plugin that the server
    runs now would not load. One that fails now and fails again stops nothing: the server does
    without it already, and whoever switched a new one on had it tried then."""
    running = _working(server)
    result = trial.run(paths, concerns=running)
    if not result["ok"] and not result.get("report"):  # no boot to judge
        _refuse(result["reason"])
    lost = {
        entry["owner"]: entry["reason"]
        for entry in result.get("report", [])
        if entry["owner"] in running and entry["status"] != "ok"
    }
    # What may not load at all is not in the boot report: the loader says why.
    for found in loader.discover(paths, config.load(paths)):
        if found.id in running and found.state not in ("load", "disabled"):
            lost[found.id] = found.reason
    if lost:
        _refuse("; ".join(f"{ident} will not load: {why}" for ident, why in sorted(lost.items())))


def _working(server: dict) -> set[str]:
    """The plugins that work in the server: what it loaded, less what failed while it booted."""
    broken = {e.get("owner") for e in server.get("boot") or [] if e.get("status") != "ok"}
    return set(server.get("plugins") or {}) - broken


def _refuse(reason: str) -> NoReturn:
    raise Refused("trial_failed", f"{reason}; the server was not restarted")


def _wait(paths: Paths, pid: int, epoch: object, timeout: float) -> dict | None:
    """web.json of the server after its restart, or None. It must not touch web.lock: the new
    server would find it taken."""
    store = JsonStore(paths.state_dir / "web.json")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and status.alive(pid):
        data = store.read()
        if data.get("pid") == pid and data.get("epoch") not in (None, epoch):
            return data
        time.sleep(_POLL_S)
    return None


def _not_back(paths: Paths, pid: int) -> str:
    if status.alive(pid):
        return _HANG.format(pid=pid)
    marker = JsonStore(paths.state_dir / "web-start.json").read()
    if marker.get("pid") == pid and marker.get("phase") == "loading":
        return _DIED
    return "the server stopped while starting; its log says why"


def _not_running(args: Any) -> int:
    return _fail(args, "no server runs", "not_running", 3)


def _still_loading(paths: Paths) -> str:
    """What to say of a server that holds the lock but does not serve yet, or ""."""
    marker = JsonStore(paths.state_dir / "web-start.json").read()
    pid = marker.get("pid")
    if marker.get("phase") != "loading" or not isinstance(pid, int) or not _locked(paths):
        return ""
    if not status.alive(pid):
        return ""
    return (
        f"the server (pid {pid}) is still loading plugins; if it hangs, stop it (kill {pid}): "
        "its next start will be in safe mode"
    )


def _fail(args: Any, message: str, code: str, exit_status: int) -> int:
    # web/ may not import cli/, so the line of cli.output is written here.
    line = json.dumps({"error": message, "code": code}) if args.json else f"actl: {message}"
    print(line, file=sys.stderr)
    return exit_status
