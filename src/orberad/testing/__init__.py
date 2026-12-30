"""Reusable test helpers and contract suites, shipped so that extensions can use them."""

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

_homes: set[Path] = set()  # every ORBERAD_HOME that a helper of this process has used


def require_home(env: Mapping[str, str] | None = None) -> None:
    """Refuse to go on without ORBERAD_HOME, before a helper writes anything: without it the
    program would use the person's own directories. The tmux server of a temporary home ends
    with this process at the latest."""
    env = os.environ if env is None else env
    if not env.get("ORBERAD_HOME"):
        raise RuntimeError("set ORBERAD_HOME to a temporary directory: test helpers require it")
    _homes.add(Path(env["ORBERAD_HOME"]).absolute())


def end_tmux(home: Path, tmux: str | None = None) -> None:
    """End the tmux server of the program in `home`, if it ever started one."""
    try:
        ident = json.loads((home / "state" / "instance.json").read_text())["id"]
    except (OSError, ValueError, KeyError, TypeError):
        return
    # the socket directory of the program
    kill_tmux(Path(f"/tmp/orberad-{os.getuid()}") / f"{ident}.sock", tmux)  # noqa: S108


def kill_tmux(sock: Path, tmux: str | None = None) -> None:
    if not sock.exists():
        return
    command = [tmux or shutil.which("tmux") or "tmux", "-S", str(sock), "kill-server"]
    try:
        subprocess.run(command, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        # the socket stays: it is the only way to the server
        print(f"cannot end the tmux server at {sock}: {error}", file=sys.stderr)
        return
    sock.unlink(missing_ok=True)


@atexit.register
def _end_all() -> None:
    """What tests and scripts left running, a failed one too. A home that is not temporary may be
    the person's: it is left alone."""
    temporary = {Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()}  # noqa: S108
    for home in _homes:
        if temporary & set(home.resolve().parents):
            end_tmux(home)
