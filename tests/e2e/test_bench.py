"""The sizes the web app is held to. The timings of scripts/bench-web need a quiet machine and
are left to it."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "bench-web"


def _within(*names: str) -> None:
    command = [sys.executable, str(SCRIPT), "--budget", "--only", ",".join(names)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count(" ok") == len(names), done.stdout


def test_the_sizes_are_within_budget() -> None:
    _within("shell", "payload", "transcript", "delta")
