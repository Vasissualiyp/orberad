"""Boot the program once in a child process, so that a plugin which hangs or takes the process
down is found before anything is written.

The child is the hidden `actl plugin _trial`. The last line it prints is its answer, a JSON
object with the reports of both boots, "report" and "light", each a list of boot entries.
Before that it prints {"loading": id} around each plugin's code, so that a hang or a dead
process can be laid at the plugin's door.
"""

from __future__ import annotations

import contextlib
import json
import os
import selectors
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentctl_core.kernel import config, selfcmd
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import ensure_dir
from agentctl_core.plugins.gitsafe import ended

TIMEOUT_S = 30.0  # [plugins] trial_timeout_s
MAX_OUTPUT = 1 << 20  # the answer is the last line, so only the end of the output is kept
_DISABLED = "disabled in config"  # boot's reason for what the owner switched off
_REPORTS = ("report", "light")
_running: set[int] = set()  # the children's process groups, until they are reaped
_guard = threading.Lock()
_stopping = threading.Event()  # set by stop_all: the server is going, no trial starts any more


class _Stopping(Exception):
    pass


def child_argv(*args: str) -> list[str]:
    """How the child is started; tests put a stand-in here."""
    return selfcmd.actl_argv(*args)


def run(
    paths: Paths,
    *,
    lock: Path | None = None,
    path: Path | None = None,
    timeout: float | None = None,
    concerns: Collection[str] | None = None,
) -> dict[str, Any]:
    """{"ok", "at", "reason", "report", "light", "seconds"}; each report is a list of
    {"id", "owner", "status", "reason"}.

    `path` is a plugin tree to load besides what is installed, `lock` a candidate lock.
    With `concerns`, the ids a change is about, a broken entry counts only if it is one of
    those or boots without the change: what is broken already never blocks another change.
    """
    if timeout is None:
        timeout = config.load(paths).get("plugins.trial_timeout_s", TIMEOUT_S)
    started = time.monotonic()
    result = _boot(paths, lock, path, timeout)
    culprit = result.pop("culprit", "")
    if culprit and concerns is not None and culprit not in concerns:
        result["reason"] += f"; switch it off first: actl plugin disable {culprit}"
    if not result["reason"]:
        broken = _broken(result)
        if concerns is not None and any(e["owner"] not in concerns for _, e in broken):
            # without a change, the boot before it is the one just made
            before = result if lock is None and path is None else _boot(paths, None, None, timeout)
            fine = {(name, e["id"]) for name in _REPORTS for e in before[name] if _fine(e)}
            broken = [(n, e) for n, e in broken if e["owner"] in concerns or (n, e["id"]) in fine]
        texts = [f"{e['id']} {e['status']}: {e['reason']}" for _, e in broken]
        result["reason"] = "; ".join(dict.fromkeys(texts))
    result["ok"] = not result["reason"]
    result["seconds"] = round(time.monotonic() - started, 3)
    return result


def _boot(paths: Paths, lock: Path | None, path: Path | None, timeout: float) -> dict[str, Any]:
    """One child; "reason" is set only when it gave no reports to judge."""
    args = ["plugin", "_trial", "--json"]
    if lock is not None:
        args += ["--lock", str(Path(lock).absolute())]
    if path is not None:
        args += ["--path", str(Path(path).absolute())]
    env = {name: value for name, value in os.environ.items() if name != "ACTL_SAFE"}
    if paths.home is not None:
        env["ACTL_HOME"] = str(paths.home)
    try:
        code, output = _child(child_argv(*args), env, timeout)
    except OSError as error:
        return _result(f"the trial could not start: {error}")
    except _Stopping:
        return _result("the server stops: no trial is started")
    if code == 0:
        return _read_answer(output)
    if code is None:
        what = f"did not finish loading in {timeout:g} s"
    else:
        what = f"stopped the process: {f'signal {-code}' if code < 0 else f'exit {code}'}"
    culprit = _loading(output)
    who = f"plugin {culprit}" if culprit else "it"
    return _result(f"{who} {what}") | {"culprit": culprit}


def _loading(output: bytes) -> str:
    """The plugin whose code was running when the child's output ended, or ""."""
    for line in reversed(output.decode("utf-8", "replace").splitlines()):
        with contextlib.suppress(ValueError, TypeError, KeyError):
            return str(json.loads(line)["loading"])
    return ""


def _child(argv: list[str], env: dict[str, str], timeout_s: float) -> tuple[int | None, bytes]:
    """(exit code, end of stdout); the code is None when the time ran out."""
    with _guard:  # stop_all() either sees this child or keeps it from starting
        if _stopping.is_set():
            raise _Stopping
        proc = subprocess.Popen(
            argv,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _running.add(proc.pid)
    deadline = time.monotonic() + timeout_s
    output = bytearray()
    try:
        _read(proc, deadline, output)
        while not ended(proc):
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(proc.args, timeout_s)
            time.sleep(0.005)
    except subprocess.TimeoutExpired:
        return None, bytes(output)
    finally:
        # Also after success: whatever the plugin started must not outlive the trial.
        _kill(proc.pid)
        with _guard:
            _running.discard(proc.pid)  # before the wait, which frees the number
        proc.wait()
        proc.stdout.close()
    return proc.returncode, bytes(output)


def stop_all() -> None:
    """End every trial still running: the web server calls it when it stops or restarts, as a
    job's thread does not get to clean up then and a hanging plugin's child would live on.
    A job that asks for a trial after this gets none: its child would have nobody to stop it."""
    with _guard:
        _stopping.set()
        for pid in _running:
            _kill(pid)


def _kill(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def _read(proc: subprocess.Popen, deadline: float, tail: bytearray) -> None:
    """Read until end of file or until the child has ended and the pipe is empty: a process it
    left behind may hold the pipe open for ever."""
    fd = proc.stdout.fileno()
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while True:
            exited = ended(proc)
            left = deadline - time.monotonic()
            if left <= 0 and not exited:
                raise subprocess.TimeoutExpired(proc.args, 0)
            if selector.select(0 if exited else min(left, 0.05)):
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                tail += chunk
                del tail[:-MAX_OUTPUT]
                if left <= 0:
                    break
            elif exited:
                break


def _read_answer(output: bytes) -> dict[str, Any]:
    lines = output.decode("utf-8", "replace").strip().splitlines()
    try:
        answer = json.loads(lines[-1])
        if answer.get("ok") is False:
            return _result(str(answer.get("reason") or "the trial boot failed"))
        reports = {name: [_entry(item) for item in answer[name]] for name in _REPORTS}
    except (IndexError, ValueError, TypeError, AttributeError, KeyError):
        return _result("it gave no answer")
    return _result("") | reports


def _broken(result: dict[str, Any]) -> list[tuple[str, dict[str, str]]]:
    return [(name, e) for name in _REPORTS for e in result[name] if not _fine(e)]


def _fine(entry: dict[str, str]) -> bool:
    return entry["status"] == "ok" or entry["reason"] == _DISABLED


def _entry(item: dict[str, Any]) -> dict[str, str]:
    return {name: str(item.get(name, "")) for name in ("id", "owner", "status")} | {
        "reason": str(item.get("reason") or "")
    }


def _result(reason: str) -> dict[str, Any]:
    return {"ok": not reason, "at": iso(), "reason": reason, "report": [], "light": []}


# What the operations that change the lock do with a trial.


def runner(paths: Paths) -> Callable[[Path, Collection[str]], dict]:
    """The trial that ops and install are given: a boot of the candidate lock."""
    return lambda path, concerns: run(paths, lock=path, concerns=concerns)


def candidate(paths: Paths, change: Callable[[dict], dict]) -> Path:
    """The lock as `change` would leave it, in a file of its own for a trial boot."""
    from agentctl_core.plugins import lock

    data = change(lock.read(paths))
    ensure_dir(paths.plugins_dir)
    fd, name = tempfile.mkstemp(prefix=".candidate-", suffix=".json", dir=paths.plugins_dir)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    return Path(name)


def checked(
    paths: Paths,
    found: Mapping[str, Any],
    ids: Sequence[str],
    change: Callable[[dict], dict],
    trial: Callable | None,
) -> bool:
    """Whether a trial ran and passed; Refused when it failed."""
    if trial is None:
        return False
    from agentctl_core.plugins import status

    concerns = set(ids)
    for ident in ids:
        concerns.update(status.dependants(list(found.values()), ident))
    path = candidate(paths, change)
    try:
        result = trial(path, concerns)
    finally:
        path.unlink(missing_ok=True)
    if not result.get("ok"):
        reason = result.get("reason") or "no reason given"
        raise Refused(
            "trial_failed", f"{', '.join(ids)} did not start: {reason}; nothing was changed"
        )
    return True
