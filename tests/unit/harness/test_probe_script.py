"""The manual probe refuses to start anything unasked. It is never run further than that here."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "probe-harness"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_no_default_harness() -> None:
    done = run()
    assert done.returncode == 2 and "usage:" in done.stderr
    assert run("--help").returncode == 0


@pytest.mark.parametrize("kind", ["claude", "codex", "opencode"])
def test_without_yes_and_a_terminal_it_refuses(kind: str) -> None:
    done = run(kind)
    assert done.returncode == 2
    assert "uses your account's allowance" in done.stdout
    assert "refusing without --yes" in done.stderr


def load():
    loader = importlib.machinery.SourceFileLoader("probe_harness", str(SCRIPT))
    spec = importlib.util.spec_from_loader("probe_harness", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_inside_an_agent_it_starts_nothing(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "started"
    stub = bin_dir / "opencode"
    stub.write_text(f"#!/bin/sh\ntouch {marker}\necho 0.0.0\n")
    stub.chmod(0o755)
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path)}
    # a process whose name is `claude` is the parent of the probe
    shell = 'exec -a claude bash -c \'"$0" "$@"; exit $?\' "$@"'
    done = subprocess.run(
        ["bash", "-c", shell, sys.executable, str(SCRIPT), "opencode", "--yes"],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 2, done.stdout + done.stderr
    assert "own terminal" in done.stderr
    assert not marker.exists()


def test_global_files_compare_content_of_the_probed_kind_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    probe = load()
    conf = tmp_path / ".config" / "opencode"
    conf.mkdir(parents=True)
    (conf / "opencode.json").write_text("aaaa")
    (tmp_path / ".claude.json").write_text("one")
    before = probe.stats("opencode")
    (tmp_path / ".claude.json").write_text("two, longer")  # Claude's own state: ignored
    os.utime(conf / "opencode.json", (1, 1))  # only the mtime: ignored
    assert probe.changed(before, probe.stats("opencode")) == []
    (conf / "opencode.json").write_text("bbbb")  # same size, other content
    names = probe.changed(before, probe.stats("opencode"))
    assert names == ["~/.config/opencode/opencode.json"]
    assert "bbbb" not in " ".join(names)
