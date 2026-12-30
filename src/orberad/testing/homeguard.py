"""No test, and no process a test starts, may reach the home of the person who runs the tests.

Switched on by naming it: ``pytest_plugins = [..., "orberad.testing.homeguard"]``. It is
not part of ``testing.isolation``, which plugins that start processes with homes of their own
making already load.

On import the homes in the environment become an empty temporary one, unless they are temporary
already, for what runs outside a single test too. From then on Python itself asks before it
starts a process, whichever way (subprocess, asyncio, os.system, os.posix_spawn, os.exec after a
fork): one that has no HOME (a program then asks the account's own), or has a home outside the
temporary directories, is refused. A test of what a program does without HOME says so with
``without_home()``.

Not seen: what a started program gives to its own children, and a home that a script removes or
composes itself.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

import pytest

# pytest's --basetemp, when it lies elsewhere than TMPDIR, is added when pytest is configured
TEMPS = [Path(tempfile.gettempdir()).resolve()]
XDG = ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME")
TOOLS = ("CLAUDE_CONFIG_DIR", "CODEX_HOME")
HOMES = ("HOME", "ORBERAD_HOME", *XDG, *TOOLS)
# NAME=/path in an argument: `env HOME=/x`, `tmux -e HOME=/x`, `sh -c "HOME=/x program"`
GIVEN = re.compile(rf"""(?:^|[\s;&|('"])({"|".join(HOMES)})=['"]?(/[^\s'";&|)]*)""")
# audit event -> where its command and its environment are among its arguments
STARTS = {
    "subprocess.Popen": (1, 3),
    "os.posix_spawn": (1, 2),
    "os.exec": (1, 2),
    "os.system": (0, None),
}
_homeless: list[None] = []  # one entry for each without_home under way


class RealHome(BaseException):
    """Not an Exception: code under test that catches everything must not hide it."""


def is_temporary(path: str | Path) -> bool:
    found = Path(path).resolve()
    return any(found != root and found.is_relative_to(root) for root in TEMPS)


@contextmanager
def without_home() -> Iterator[None]:
    """Let processes without HOME start; a home that is not temporary stays refused."""
    _homeless.append(None)
    try:
        yield
    finally:
        _homeless.pop()


def check_env(env: Mapping | None) -> None:
    """Raise RealHome unless a process with this environment has only temporary homes."""
    env = {os.fsdecode(k): os.fsdecode(v) for k, v in (os.environ if env is None else env).items()}
    if not env.get("HOME") and not _homeless:
        raise RealHome("a test starts a process without HOME: it would use the account's own home")
    for name in HOMES:
        if env.get(name) and not is_temporary(env[name]):
            raise RealHome(f"a test starts a process with {name}={env[name]}, not a temporary one")


def check_command(command: object) -> None:
    """Raise RealHome when an argument sets a home that is not temporary."""
    words = command if isinstance(command, (list, tuple)) else [command]
    for word in words:
        for name, path in GIVEN.findall(os.fsdecode(word)):
            if not is_temporary(path):
                raise RealHome(f"a test starts a command that sets {name}={path}")


def _leave_home() -> tempfile.TemporaryDirectory | None:
    """Homes that are not temporary become ones that are; a guard before this one is kept."""
    if os.environ.get("HOME") and is_temporary(os.environ["HOME"]):
        kept, home = None, Path(os.environ["HOME"])
    else:
        kept = tempfile.TemporaryDirectory(prefix="orberad-test-home-", ignore_cleanup_errors=True)
        home = Path(kept.name)
        os.environ["HOME"] = str(home)
    for name in ("ORBERAD_HOME", *XDG, *TOOLS):
        if os.environ.get(name) and is_temporary(os.environ[name]):
            continue
        if name in TOOLS:
            os.environ.pop(name, None)
        else:
            os.environ[name] = str(home / ("orberad" if name == "ORBERAD_HOME" else name.lower()))
    return kept


def _asked(event: str, args: tuple) -> None:
    if event in STARTS:
        command, env = STARTS[event]
        check_env(None if env is None else args[env])
        check_command(args[command])


def pytest_configure(config: pytest.Config) -> None:
    if base := config.option.basetemp:
        TEMPS.append(Path(base).resolve())


_kept = _leave_home()  # removed when the run ends
sys.addaudithook(_asked)
