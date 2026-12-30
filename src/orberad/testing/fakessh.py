"""A fake `ssh` for tests: the remote command runs here, as another machine with a home of its
own. It is detached from the caller's process tree, as a command of sshd would be."""

from __future__ import annotations

import itertools
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

MAP_ENV = "ORBERAD_FAKESSH_MAP"  # JSON {"<destination>": {"home": "<dir>", "host": "<host name>"}}
BANNER_ENV = "ORBERAD_FAKESSH_BANNER"  # printed to stdout before running, when set
LOG_ENV = "ORBERAD_FAKESSH_LOG"  # when set, each argv is appended to this file as one JSON line
DOWN_ENV = "ORBERAD_FAKESSH_DOWN"  # a file; each line names a destination that does not answer
# Put on the path of `orberad node call`, and of nothing else: the stand-in is no sshd that the node
# could see above itself, so its relay seam is told "ssh" (relaymark/sitecustomize.py).
RELAY_MARK = Path(__file__).with_name("relaymark")
# what the other machine would not have from the caller
_NOT_SHARED = ("ORBERAD_AGENT", "TMUX", "TMUX_PANE")


def write_script(directory: Path) -> Path:
    """Write the program to give as ORBERAD_SSH_BIN into `directory`."""
    script = directory / "ssh"
    runner = f"{shlex.quote(sys.executable)} -P -m orberad.testing.fakessh"
    script.write_text(f'#!/bin/sh\nexec {runner} "$@"\n')
    script.chmod(0o755)
    return script


def environment(
    script: Path, machines: Mapping[str, Path], down: Path | None = None
) -> dict[str, str]:
    """What makes orberad reach `machines` (name -> home directory) through the stand-in."""
    table = {name: {"home": str(home), "host": name} for name, home in machines.items()}
    env = {"ORBERAD_SSH_BIN": str(script), MAP_ENV: json.dumps(table)}
    if down is not None:
        env[DOWN_ENV] = str(down)
    return env


def install(directory: Path, monkeypatch: Any, machines: Mapping[str, Path]) -> Path:
    script = write_script(directory)
    for name, value in environment(script, machines).items():
        monkeypatch.setenv(name, value)
    return script


def _down(destination: str) -> bool:
    path = os.environ.get(DOWN_ENV)
    try:
        return bool(path) and destination in Path(path).read_text(encoding="utf-8").split()
    except FileNotFoundError:
        return False


def _environment(machine: Mapping[str, str]) -> dict[str, str]:
    home = Path(machine["home"])
    env = {k: v for k, v in os.environ.items() if k not in _NOT_SHARED}
    env |= {
        "HOME": str(home),
        "ORBERAD_HOME": str(home / "orberad"),
        "ORBERAD_HOST_NAME": machine["host"],
    }
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        env[f"XDG_{name}_HOME"] = str(home / "xdg" / name.lower())
    # an orberad installed for the caller is not installed on the other machine
    directories = env.get("PATH", "").split(os.pathsep)
    env["PATH"] = os.pathsep.join(d for d in directories if not os.path.exists(f"{d}/orberad"))
    return env


def _marked(words: list[str], env: Mapping[str, str]) -> Mapping[str, str]:
    """`env` for the command `words`: with the mark of the relay when it is `orberad node call`."""
    if ("node", "call") not in itertools.pairwise(words):
        return env
    path = [str(RELAY_MARK), env.get("PYTHONPATH", "")]
    return {**env, "PYTHONPATH": os.pathsep.join(p for p in path if p)}


def _detached(words: list[str], cwd: str, env: Mapping[str, str]) -> int:
    """Run through a double fork, in the same process group so that a kill still reaches it."""
    result_read, result_write = os.pipe()
    go_read, go_write = os.pipe()
    middle = os.fork()
    if middle == 0:
        if os.fork() == 0:
            os.close(result_read)
            os.close(go_write)
            os.read(go_read, 1)  # until the middle process is gone and this one has no kin
            try:
                code = subprocess.run(words, cwd=cwd, env=dict(env), check=False).returncode
            except OSError as error:
                print(f"{words[0]}: {error.strerror}", file=sys.stderr)
                code = 127
            os.write(result_write, str(code).encode())
        os._exit(0)
    os.close(result_write)
    os.waitpid(middle, 0)
    os.write(go_write, b".")
    code = os.read(result_read, 16)
    return int(code) if code else 255


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if os.environ.get(LOG_ENV):
        with open(os.environ[LOG_ENV], "a", encoding="utf-8") as log:
            log.write(json.dumps(argv) + "\n")
    try:
        destination, command = argv[argv.index("--") + 1 :]
    except ValueError:
        print("ssh: expected -- DESTINATION COMMAND", file=sys.stderr)
        return 255
    if _down(destination):
        print(f"ssh: connect to host {destination} port 22: Connection refused", file=sys.stderr)
        return 255
    machine = json.loads(os.environ.get(MAP_ENV, "{}")).get(destination)
    if machine is None:
        print(f"ssh: Could not resolve hostname {destination}", file=sys.stderr)
        return 255
    if os.environ.get(BANNER_ENV):
        print(os.environ[BANNER_ENV], flush=True)
    words = shlex.split(command)
    if words[:1] == ["python3"]:
        words[0] = sys.executable
    return _detached(words, machine["home"], _marked(words, _environment(machine)))


if __name__ == "__main__":
    sys.exit(main())
