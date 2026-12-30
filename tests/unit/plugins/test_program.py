"""Plugins through the real program: what imports them, what survives a bad one, the trial boot."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from orberad.testing import plugins as helpers
from orberad.testing.web import PERSON

HANG = "import time\ntime.sleep(600)\n"
EXIT = "import os\nos._exit(9)\n"


def orberad(home: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run the program as a person would, whoever runs the tests."""
    return subprocess.run(
        [sys.executable, "-c", PERSON, *args],
        env=_environment(home) | (env or {}),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _environment(home: Path) -> dict:
    return dict(os.environ) | {"ORBERAD_HOME": str(home)}


def install(tmp_path: Path, trees: dict[str, str]) -> Path:
    """An ORBERAD_HOME with linked plugins; a value is code that runs when the plugin is
    imported."""
    home = tmp_path / "home-of-plugins"
    made = []
    for plugin_id, code in trees.items():
        tree = helpers.make_tree(tmp_path / plugin_id, plugin_id)
        package = tree / "src" / f"orberad_{plugin_id}"
        init = package / "__init__.py"
        init.write_text(code + init.read_text())
        made.append(tree)
    helpers.home_with(made, home, linked=True)
    (home / "config").mkdir(parents=True, exist_ok=True)
    (home / "config" / "config.toml").write_text(
        "[plugins]\ntrial_timeout_s = 4\nimport_warn_s = 0.2\n"
    )
    return home


def states(home: Path) -> dict[str, str]:
    done = orberad(home, "--json", "plugin", "ls")
    assert done.returncode == 0, done.stderr
    return {row["id"]: row["state"] for row in json.loads(done.stdout)["plugins"]}


@pytest.mark.parametrize("code", [HANG, EXIT], ids=["hang", "exit"])
def test_a_plugin_that_takes_the_process_can_be_switched_off(tmp_path: Path, code: str) -> None:
    home = install(tmp_path, {"bad": code})
    assert states(home) == {"bad": "ok"}  # listing imports nothing
    done = orberad(home, "plugin", "disable", "bad")
    assert done.returncode == 0, done.stderr
    assert states(home) == {"bad": "disabled"}
    assert orberad(home, "plugin", "remove", "bad", "--yes").returncode == 0


@pytest.mark.parametrize(
    ("code", "what"),
    [(HANG, "did not finish loading in 4 s"), (EXIT, "stopped the process: exit 9")],
    ids=["hang", "exit"],
)
def test_enabling_another_names_the_plugin_at_fault(tmp_path: Path, code: str, what: str) -> None:
    home = install(tmp_path, {"bad": code, "good": ""})
    assert orberad(home, "plugin", "disable", "good").returncode == 0
    done = orberad(home, "plugin", "enable", "good")
    assert done.returncode == 3, done.stderr
    assert f"plugin bad {what}" in done.stderr
    assert "orberad plugin disable bad" in done.stderr
    assert states(home)["good"] == "disabled"


@pytest.mark.parametrize(
    "code",
    ["raise KeyboardInterrupt\n", "raise SystemExit(3)\n", "import sys\nsys.exit()\n",
     "class Odd(BaseException):\n    pass\nraise Odd\n", "raise ValueError('broken')\n"],
    ids=["interrupt", "system-exit", "sys-exit", "base-exception", "error"],
)  # fmt: skip
def test_a_broken_plugin_stops_nothing_else(tmp_path: Path, code: str) -> None:
    home = install(tmp_path, {"bad": code, "good": ""})
    done = orberad(home, "--json", "doctor")
    report = {e["id"]: e["status"] for e in json.loads(done.stdout)["boot"]}
    assert (report["bad"], report["good"]) == ("failed", "ok")
    # What is broken already does not block a change of another plugin.
    assert orberad(home, "plugin", "disable", "good").returncode == 0
    enabled = orberad(home, "plugin", "enable", "good")
    assert enabled.returncode == 0, enabled.stderr
    assert orberad(home, "plugin", "disable", "bad").returncode == 0
    again = orberad(home, "plugin", "enable", "bad")
    assert again.returncode == 3 and "bad failed" in again.stderr


@pytest.mark.parametrize(
    "argv",
    [
        ["plugin", "ls"],
        ["--json", "plugin", "ls"],
        ["plugin", "info", "mark"],
        ["--safe", "doctor"],
        ["--json", "--safe", "ls"],
        ["--version"],
        ["--safe", "--version"],
        ["hook", "claude", "stop"],
    ],
    ids=" ".join,
)
def test_no_plugin_code_is_imported(tmp_path: Path, argv: list[str]) -> None:
    proof = tmp_path / "imported"
    home = install(tmp_path, {"mark": f"open({str(proof)!r}, 'w').close()\n"})
    done = orberad(home, *argv)
    assert done.returncode in (0, 1), done.stderr  # doctor may find something to say
    assert not proof.exists()
    if argv[0] != "hook":
        orberad(home, "ls")
        assert proof.exists()  # the plugin would have left its mark


def test_orberad_safe_in_the_environment(tmp_path: Path) -> None:
    proof = tmp_path / "imported"
    home = install(tmp_path, {"mark": f"open({str(proof)!r}, 'w').close()\n"})
    done = orberad(home, "doctor", env={"ORBERAD_SAFE": "1"})
    assert "safe mode: ORBERAD_SAFE=1" in done.stdout
    assert not proof.exists()


def test_the_trial_prints_both_reports(tmp_path: Path) -> None:
    home = install(tmp_path, {"good": "print('noise', end='')\n"})
    done = orberad(home, "plugin", "_trial", "--json")
    assert done.returncode == 0, done.stderr
    answer = json.loads(done.stdout.splitlines()[-1])
    for name in ("report", "light"):
        assert {"id": "good", "owner": "good", "status": "ok", "reason": ""} in answer[name]


def test_without_plugins_the_loader_is_not_even_imported(tmp_path: Path) -> None:
    """The base alone boots as fast as before the framework."""
    code = (
        "import sys\n"
        "from orberad import builtin\n"
        "from orberad.kernel import config\n"
        "from orberad.kernel.paths import Paths\n"
        "env = {'ORBERAD_HOME': sys.argv[1]}\n"
        "builtin.contributors(config=config.load(Paths.from_env(env)), env=env)\n"
        "print('orberad.plugins.loader' in sys.modules)\n"
    )
    run = [sys.executable, "-c", code]
    alone = subprocess.run(
        [*run, str(tmp_path / "alone")], capture_output=True, text=True, check=False
    )
    assert alone.stdout.strip() == "False", alone.stderr
    home = install(tmp_path, {"good": ""})
    used = subprocess.run([*run, str(home)], capture_output=True, text=True, check=False)
    assert used.stdout.strip() == "True", used.stderr
