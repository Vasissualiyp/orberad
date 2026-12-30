"""`orberad plugin new`: the plugin it writes passes `check` and its own tests."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

import orberad
from orberad import plugins as package
from orberad.kernel.errors import OrberadError, Refused
from orberad.plugins import scaffold

SRC = Path(orberad.__file__).resolve().parents[1]

# Stands in for orberad.testing.plugins in the new plugin's tests when it is not there.
HELPERS = """
import importlib, os, sys, tomllib, types
from pathlib import Path

try:
    import orberad.testing.plugins
except ImportError:
    from orberad import builtin, testing
    from orberad.kernel import config
    from orberad.kernel.boot import boot
    from orberad.kernel.paths import Paths

    def boot_with(tree):
        entry = tomllib.loads((tree / "plugin.toml").read_text())["entry"]["python"]
        module, _, name = entry.partition(":")
        sys.path.append(str(tree / "src"))
        paths = Paths.from_env()
        loaded = config.load(paths)
        extra = [getattr(importlib.import_module(module), name)()]
        found = builtin.contributors(config=loaded, env=os.environ, backend="fixture", extra=extra)
        return boot(found, paths=paths, config=loaded)

    def report_of(booted, plugin_id):
        return next(e for e in booted.report if e.owner == plugin_id)

    def contract(tree):
        return [e.reason for e in boot_with(tree).report if e.status != "ok"]

    helpers = types.ModuleType("orberad.testing.plugins")
    helpers.boot_with, helpers.report_of, helpers.contract = boot_with, report_of, contract
    sys.modules[helpers.__name__] = testing.plugins = helpers
"""


def _check_id(plugin_id: str) -> None:
    if not plugin_id.replace("-", "a").isalnum() or plugin_id == "core":
        raise OrberadError(f"not a plugin id: {plugin_id!r}")


@pytest.fixture(autouse=True)
def manifest(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        importlib.import_module("orberad.plugins.manifest")
    except ImportError:
        module = ModuleType("orberad.plugins.manifest")
        module.check_id = _check_id
        module.package_name = lambda plugin_id: "orberad_" + plugin_id.replace("-", "_")
        monkeypatch.setitem(sys.modules, module.__name__, module)
        monkeypatch.setattr(package, "manifest", module, raising=False)


def test_the_files(tmp_path: Path) -> None:
    made = scaffold.new("my-demo", tmp_path / "out")
    root = Path(made["dir"])
    assert made["files"] == sorted(
        [
            ".gitignore",  # byte code of a check or a run must not be committed: add refuses it
            "LICENSE",
            "README.md",
            "plugin.toml",
            "pyproject.toml",
            "src/orberad_my_demo/__init__.py",
            "src/orberad_my_demo/plugin.py",
            "src/orberad_my_demo/static/page.js",
            "tests/conftest.py",
            "tests/test_plugin.py",
        ]
    )
    data = tomllib.loads((root / "plugin.toml").read_text())
    assert (data["id"], data["name"]) == ("my-demo", "My Demo")
    assert data["entry"]["python"] == "orberad_my_demo:contributor"
    assert "GNU AFFERO" in (root / "LICENSE").read_text()
    for file in made["files"]:
        if file != "LICENSE":
            assert "{{" not in (root / file).read_text()


def test_default_directory_and_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert scaffold.new("demo", None)["dir"] == str(tmp_path / "orberad-demo")
    with pytest.raises(Refused, match="not an empty directory"):
        scaffold.new("demo", None)
    (tmp_path / "file").write_text("")
    with pytest.raises(Refused):
        scaffold.new("demo", tmp_path / "file")
    (tmp_path / "empty").mkdir()
    assert scaffold.new("demo", tmp_path / "empty")["files"]
    with pytest.raises(OrberadError):
        scaffold.new("core", tmp_path / "core")
    assert not (tmp_path / "core").exists()


def test_the_new_plugins_own_tests_pass(tmp_path: Path) -> None:
    root = Path(scaffold.new("my-demo", tmp_path / "out")["dir"])
    helpers = tmp_path / "helpers"
    helpers.mkdir()
    (helpers / "stand_in_helpers.py").write_text(HELPERS)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(SRC), str(helpers)])}
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "stand_in_helpers",
        "-p",
        "no:cacheprovider",
    ]
    done = subprocess.run(
        command, check=False, cwd=root, env=env, capture_output=True, text=True, timeout=90
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "2 passed" in done.stdout


def test_check_accepts_the_new_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the real manifest reader and the real hidden trial entry."""
    from orberad.kernel import config
    from orberad.kernel.paths import Paths
    from orberad.plugins import lint

    root = scaffold.new("my-demo", tmp_path / "out")["dir"]
    paths = Paths.from_env()
    result = lint.check(paths, config.load(paths), root)
    assert result["ok"] and not result["problems"], json.dumps(result)
