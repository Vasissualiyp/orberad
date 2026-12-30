"""Two machines on one computer, box1 and box2, for the demo and the tests: each has a home and an
ACTL_HOME of its own and reaches the other through the stand-in ssh. box1 holds the groups.

Everything lies under one directory. The tmux servers are the program's own, one per ACTL_HOME;
`stop` ends both."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import fakessh, require_home
from agentctl_core.tmux.server import default_server

NAMES = ("box1", "box2")
# Commands run as one agent, which may end what it started: the same whether a person or a coding
# agent runs this. Without it, the latter would be an unknown agent, which may end nothing.
CALLER = "fake-000000000de0"
_KEPT = ("ACTL_TMUX_BIN", "ACTL_LOG")


@dataclass
class TwoHosts:
    root: Path  # everything lives under it and stays
    homes: dict[str, Path]  # each ACTL_HOME is <home>/"actl"
    down: Path  # names the machines that do not answer
    env: dict[str, dict[str, str]]  # per machine

    def actl(
        self, *args: str, on: str = "box1", timeout: float = 30.0
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-P", "-m", "agentctl_core", *args],
            env={**self.env[on], "ACTL_AGENT": CALLER},
            cwd=self.homes[on],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def json(self, *args: str, on: str = "box1") -> Any:
        done = self.actl(*args, "--json", on=on)
        assert done.returncode == 0, f"actl {' '.join(args)} on {on}: {done.stderr.strip()}"
        return json.loads(done.stdout)

    def set_down(self, name: str, down: bool) -> None:
        names = set(self.down.read_text().split()) - {name}
        if down:
            names.add(name)
        self.down.write_text("".join(f"{n}\n" for n in sorted(names)))

    def stop(self) -> None:
        for env in self.env.values():
            default_server(Paths.from_env(env)).kill_server()


def make(root: Path, *, work_s: float = 0.05) -> TwoHosts:
    """Set both machines up under `root`, an empty or new directory."""
    require_home()
    root = root.resolve()
    homes = {name: root / name for name in NAMES}
    for directory in (root / "bin", *homes.values()):
        directory.mkdir(parents=True, exist_ok=True)
    down = root / "down"
    down.write_text("")
    shared = fakessh.environment(fakessh.write_script(root / "bin"), homes, down)
    outside = {
        k: v
        for k, v in os.environ.items()
        if (k in _KEPT or not k.startswith("ACTL_")) and k not in ("TMUX", "TMUX_PANE")
    }
    env = {}
    for name, other in zip(NAMES, reversed(NAMES), strict=True):
        home = homes[name]
        _configure(home, other, shared, work_s)
        xdg = {
            f"XDG_{kind}_HOME": str(home / "xdg" / kind.lower())
            for kind in ("CONFIG", "DATA", "STATE", "CACHE")
        }
        own = {"HOME": str(home), "ACTL_HOME": str(home / "actl"), "ACTL_HOST_NAME": name}
        env[name] = {**outside, **shared, **xdg, **own}
        require_home(env[name])
    return TwoHosts(root, homes, down, env)


def _configure(home: Path, other: str, shared: dict[str, str], work_s: float) -> None:
    def text(value: str) -> str:  # a JSON string is a TOML string
        return json.dumps(value, ensure_ascii=False)

    lines = ["[[hosts]]", f"name = {text(other)}", "[fleet]", f"hub = {text(NAMES[0])}"]
    # [agents.env] carries the stand-in into the agents' MCP servers, which run in their panes
    lines += ["[harness.fake]", f"work_s = {work_s}", "[agents.env]"]
    lines += [f"{name} = {text(value)}" for name, value in shared.items()]
    config = home / "actl" / "config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # an actl of its own, where a call from the other machine looks first
    program = home / ".local" / "bin" / "actl"
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -P -m agentctl_core "$@"\n')
    program.chmod(0o755)
