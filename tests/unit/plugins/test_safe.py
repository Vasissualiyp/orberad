"""The start marker: when the web server goes into safe mode by itself."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from orberad import builtin
from orberad.kernel import config as configs
from orberad.kernel.paths import Paths
from orberad.plugins import safe

STARTED = "2030-01-01T12:00:00+00:00"


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


def _file(paths: Paths):
    return paths.state_dir / "web-start.json"


def _marker(paths: Paths) -> dict:
    return json.loads(_file(paths).read_text())


def _left(paths: Paths, *, pid: int, phase: str) -> None:
    paths.state_dir.mkdir(parents=True, exist_ok=True)
    data = {"pid": pid, "phase": phase, "started": STARTED, "safe": False, "reason": ""}
    _file(paths).write_text(json.dumps(data))


@pytest.fixture
def dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


@pytest.mark.parametrize("surface", ["cli", "web"])
def test_without_a_marker_only_the_environment_counts(paths: Paths, surface: str) -> None:
    assert safe.decide(paths, {}, surface) == (False, "")
    assert safe.decide(paths, {"ORBERAD_SAFE": "0"}, surface) == (False, "")
    assert safe.decide(paths, {"ORBERAD_SAFE": "1"}, surface) == (True, "ORBERAD_SAFE=1")


def test_a_first_start_is_marked_loading_and_is_not_safe(paths: Paths) -> None:
    safe.begin(paths)
    found = _marker(paths)
    assert (found["pid"], found["phase"], found["safe"]) == (os.getpid(), "loading", False)
    assert found["started"] and found["v"] == 1
    assert safe.decide(paths, {}, "web") == (False, "")


def test_a_start_that_died_while_loading_makes_the_next_one_safe(
    paths: Paths, dead_pid: int
) -> None:
    _left(paths, pid=dead_pid, phase="loading")
    safe.begin(paths)
    why = f"the last start of the server stopped while loading plugins (at {STARTED})"
    assert safe.decide(paths, {}, "web") == (True, why)
    assert (_marker(paths)["phase"], _marker(paths)["safe"]) == ("loading", True)
    # the command line loads plugins as before: it is how the bad one is found and removed
    assert safe.decide(paths, {}, "cli") == (False, "")


def test_our_own_pid_in_an_old_marker_is_an_earlier_process(paths: Paths) -> None:
    _left(paths, pid=os.getpid(), phase="loading")
    safe.begin(paths)
    assert safe.decide(paths, {}, "web")[0] is True


@pytest.mark.parametrize(("pid", "phase"), [("parent", "loading"), ("dead", "up")])
def test_a_living_server_or_one_that_served_is_no_failed_start(
    paths: Paths, dead_pid: int, pid: str, phase: str
) -> None:
    _left(paths, pid=os.getppid() if pid == "parent" else dead_pid, phase=phase)
    safe.begin(paths)
    assert safe.decide(paths, {}, "web") == (False, "")


def test_up_and_end(paths: Paths) -> None:
    safe.begin(paths)
    safe.up(paths)
    assert _marker(paths)["phase"] == "up"
    safe.end(paths)
    assert not _file(paths).exists()
    safe.up(paths)  # without a marker there is nothing to move on
    assert not _file(paths).exists()
    safe.end(paths)


def test_up_leaves_the_marker_of_another_process(paths: Paths, dead_pid: int) -> None:
    _left(paths, pid=dead_pid, phase="loading")
    safe.up(paths)
    assert _marker(paths)["phase"] == "loading"
    # and its answer is not this process's
    assert safe.decide(paths, {}, "web") == (False, "")


def test_orberad_safe_is_the_reason_the_marker_keeps(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ORBERAD_SAFE", "1")
    safe.begin(paths)
    assert safe.decide(paths, {}, "web") == (True, "ORBERAD_SAFE=1")


def test_web_safe_mode_leaves_out_extra_entries_too(paths: Paths, dead_pid: int) -> None:
    env = {"ORBERAD_CONTRIB": "no.such.module:plugin", "ORBERAD_HOME": str(paths.home)}
    settings = configs.load(paths)

    def extras(surface: str) -> list[str]:
        found = builtin.contributors(config=settings, env=env, surface=surface)
        return [c.id for c in found if c.id == "no.such.module:plugin"]

    _left(paths, pid=dead_pid, phase="loading")
    safe.begin(paths)
    assert extras("web") == []
    assert extras("cli") == ["no.such.module:plugin"]
