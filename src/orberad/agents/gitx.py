"""The git calls the agent operations share.

An agent can write the configuration of the repository it works in, and git runs commands that a
configuration names. So no call here lets a repository's own file-system monitor, hooks or content
filters run, nor lets git reach a remote (what a partial clone lacks stays missing), nor takes a
GIT_* variable from the caller. The person's own global filters still work.
"""

from __future__ import annotations

import contextlib
import os
import re
import selectors
import signal
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

OUTPUT_MAX = 2 * 1024 * 1024
# core.hooksPath does not reach the hooks a configuration defines; their events are switched off
_HOOK_EVENTS = ("post-checkout", "post-index-change", "reference-transaction")
SAFE = (
    *("-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}"),
    *(part for event in _HOOK_EVENTS for part in ("-c", f"hook.{event}.enabled=false")),
)
_ENV = {
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "none",  # for a git that does not know the line above
    "GIT_OPTIONAL_LOCKS": "0",  # a status never takes the index lock an agent may need
    "GIT_TERMINAL_PROMPT": "0",
}
_LOCAL_SCOPES = ("local", "worktree")
_FILTER = re.compile(r"filter\..*\.(?:clean|smudge|process|required)", re.S)


def environment() -> dict[str, str]:
    """The caller's, without its GIT_*: they name configuration, directories, programs and trace
    files."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | _ENV


def _without_filters(cwd: str | Path) -> dict[str, str]:
    """Settings that empty the content filters the repository's own configuration defines."""
    asked = ("config", "--show-scope", "--null", "--name-only", "--list")
    # a name need not be UTF-8, and git has to get the same bytes back
    code, out = _run(cwd, *asked, errors="surrogateescape")
    if code == -1:
        raise ValueError("the configuration could not be read")
    fields = out.split("\0") if code == 0 else []
    return {
        name: "false" if name.endswith(".required") else ""
        for scope, name in zip(fields[::2], fields[1::2], strict=False)
        if scope in _LOCAL_SCOPES and _FILTER.fullmatch(name)
    }


def run(cwd: str | Path, *args: str, timeout: float = 5) -> tuple[int, str]:
    """(exit code, stdout) of `git -C cwd ...`, git's stderr in place of stdout when it fails;
    (-1, "") when git cannot run, takes too long or says too much."""
    try:
        off = _without_filters(cwd) if args[0] in ("status", "worktree", "reset") else {}
    except ValueError:
        return -1, ""
    return _run(cwd, *args, timeout=timeout, config=off)


def _run(
    cwd: str | Path,
    *args: str,
    timeout: float = 5,
    config: Mapping[str, str] | None = None,
    errors: str = "replace",
) -> tuple[int, str]:
    env = environment()
    if config:  # not `-c`: it cannot name a setting that holds "="
        env["GIT_CONFIG_COUNT"] = str(len(config))
        for number, (name, value) in enumerate(config.items()):
            env |= {f"GIT_CONFIG_KEY_{number}": name, f"GIT_CONFIG_VALUE_{number}": value}
    try:
        process = subprocess.Popen(
            ["git", "-C", str(cwd), *SAFE, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
    except (OSError, ValueError):
        return -1, ""
    try:
        found = _collect(process, time.monotonic() + timeout)
    finally:
        _end(process)
    if found is None:
        return -1, ""
    code = process.returncode
    return code, found[0 if code == 0 else 1].decode("utf-8", errors)


def _collect(process: subprocess.Popen, deadline: float) -> tuple[bytes, bytes] | None:
    """What it printed, or None when the time or the size limit was passed."""
    parts = (bytearray(), bytearray())
    with selectors.DefaultSelector() as selector:
        for pipe, part in zip((process.stdout, process.stderr), parts, strict=True):
            selector.register(pipe, selectors.EVENT_READ, part)
        while selector.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            for key, _events in selector.select(left):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                key.data.extend(chunk)
                if len(key.data) > OUTPUT_MAX:
                    return None
    try:
        process.wait(max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return None
    return bytes(parts[0]), bytes(parts[1])


def _end(process: subprocess.Popen) -> None:
    """Kill what did not end, with its whole group: a grandchild may still hold a pipe. A git
    in uninterruptible I/O is not waited for long."""
    if process.returncode is None:  # not reaped, so the number is still its own
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(1)
    for pipe in (process.stdout, process.stderr):
        pipe.close()


def top(cwd: str | Path) -> Path | None:
    """The top directory of the work tree, or None outside one."""
    code, out = run(cwd, "rev-parse", "--show-toplevel")
    return Path(out.removesuffix("\n")) if code == 0 and out.strip() else None


def exclude(cwd: str | Path, entry: str = "/.orberad/") -> bool:
    """Add `entry` to the repository's info/exclude once; True when it was added."""
    code, out = run(cwd, "rev-parse", "--git-path", "info/exclude")
    if code != 0 or not out.strip():
        return False
    path = Path(cwd) / out.removesuffix("\n")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        return False  # never write through a link, or wait on a pipe
    try:
        text = path.read_text(errors="surrogateescape") if path.exists() else ""
        if entry in text.splitlines():
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            handle.write(("\n" if text and not text.endswith("\n") else "") + entry + "\n")
    except OSError:
        return False
    return True


def state(cwd: str | Path) -> dict[str, Any]:
    """{"repo": True, "branch", "dirty": changed paths, "head"}; {} outside a repository.
    A submodule counts when its commit changed: looking into it would run its own configuration."""
    code, changed = run(cwd, "status", "--porcelain", "--ignore-submodules=dirty")
    if code != 0:
        return {}
    branch = run(cwd, "symbolic-ref", "--short", "-q", "HEAD")[1].strip()  # "" when detached
    code, head = run(cwd, "rev-parse", "--short", "-q", "--verify", "HEAD")
    dirty = len(changed.splitlines())
    return {
        "repo": True,
        "branch": branch,
        "dirty": dirty,
        "head": head.strip() if code == 0 else "",
    }
