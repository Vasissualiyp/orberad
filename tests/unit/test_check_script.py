"""scripts/check keeps its temporary files in one directory and removes it, however the run ends."""

import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parents[2] / "scripts" / "check"
STUB = """#!/usr/bin/env bash
printf '%s\\n' "$TMPDIR" "$NODE_COMPILE_CACHE" "$*" > "$STUB_RECORD.part"
mv "$STUB_RECORD.part" "$STUB_RECORD"
touch "$TMPDIR/left-behind"
mkdir -p "$NODE_COMPILE_CACHE"
touch "$NODE_COMPILE_CACHE/entry"
if [[ -n "${STUB_WAIT:-}" ]]; then exec sleep 60; fi
exit "${STUB_RC:-0}"
"""


@pytest.fixture
def neighbour():
    """A directory that looks like the script's own, made by someone else: it must survive."""
    path = Path(tempfile.mkdtemp(prefix="orberad-ck.", dir="/tmp"))
    (path / "keep").write_text("x")
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    stub = tmp_path / "python"
    stub.write_text(STUB)
    stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in ("TMPDIR", "NODE_COMPILE_CACHE")}
    env.update(PYTHON=str(stub), STUB_RECORD=str(tmp_path / "record"), **extra)
    return env


def _record(tmp_path: Path) -> tuple[Path, Path, str]:
    tmpdir, cache, argv = (tmp_path / "record").read_text().splitlines()
    return Path(tmpdir), Path(cache), argv


@pytest.mark.parametrize(
    ("code", "mode"), [("0", "size"), ("1", "size"), ("0", "unit"), ("1", "unit")]
)
def test_the_run_leaves_nothing_behind(
    tmp_path: Path, neighbour: Path, code: str, mode: str
) -> None:
    run = subprocess.run(
        [str(CHECK), mode],
        env=_env(tmp_path, STUB_RC=code),
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == int(code), run.stderr
    tmpdir, cache, argv = _record(tmp_path)
    assert tmpdir.parent == Path("/tmp")
    assert tmpdir.name.startswith("orberad-ck.")
    assert cache.parent == tmpdir
    if mode == "unit":
        basetemp = Path(argv.split("--basetemp=")[1].split()[0])
        assert basetemp.parent == tmpdir
    assert not tmpdir.exists()
    assert (neighbour / "keep").read_text() == "x"


def test_a_terminated_run_leaves_nothing_behind(tmp_path: Path, neighbour: Path) -> None:
    proc = subprocess.Popen(
        [str(CHECK), "size"],
        env=_env(tmp_path, STUB_WAIT="1"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + 30
    while not (tmp_path / "record").exists():
        assert time.monotonic() < deadline, "the stub never ran"
        time.sleep(0.05)
    os.killpg(proc.pid, signal.SIGTERM)
    assert proc.wait(timeout=30) == 143
    tmpdir, _, _ = _record(tmp_path)
    assert not tmpdir.exists()
    assert (neighbour / "keep").read_text() == "x"


def test_a_nested_run_uses_its_parents_directory_and_leaves_it(tmp_path: Path) -> None:
    parent = tmp_path / "parent"
    parent.mkdir()
    run = subprocess.run(
        [str(CHECK), "size"],
        env=_env(tmp_path, ORBERAD_CHECK_TMP=str(parent)),
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    tmpdir, _, _ = _record(tmp_path)
    assert tmpdir == parent
    assert (parent / "left-behind").exists()
