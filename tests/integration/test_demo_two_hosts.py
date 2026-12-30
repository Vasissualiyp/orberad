"""`scripts/demo-two-hosts`, and the stand-in ssh that takes a machine away."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from agentctl_core.testing import fakessh

DEMO = Path(__file__).resolve().parents[2] / "scripts" / "demo-two-hosts"


@pytest.mark.slow
@pytest.mark.timeout(150)
def test_demo_runs(tmp_path: Path, real_tmux_bin: str) -> None:
    env = {**os.environ, "ACTL_HOME": str(tmp_path / "demo"), "PYTHON": sys.executable}
    done = subprocess.run(
        [str(DEMO)], env=env, capture_output=True, text=True, timeout=120, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "\nok: 9 steps in " in done.stdout


def test_demo_refuses_a_directory_in_use(tmp_path: Path) -> None:
    (tmp_path / "something").write_text("")
    env = {**os.environ, "ACTL_HOME": str(tmp_path)}
    done = subprocess.run([str(DEMO)], env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 1 and "not empty" in done.stderr


def test_a_machine_named_in_the_down_file_does_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    down = tmp_path / "down"
    script = fakessh.write_script(tmp_path)
    for name, value in fakessh.environment(script, {"box2": tmp_path}, down).items():
        monkeypatch.setenv(name, value)
    argv = ["--", "box2", "echo there"]

    down.write_text("box2\n")
    assert fakessh.main(argv) == 255
    assert "connect to host box2 port 22: Connection refused" in capfd.readouterr().err

    down.write_text("box20\n")  # another name
    assert fakessh.main(argv) == 0
    assert capfd.readouterr().out == "there\n"
