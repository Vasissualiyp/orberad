"""The helpers of agentctl_core.testing.plugins and the contributor of the plugin framework.

The loader, the lock, the manifest reader and the linter are stood in for here: only their
interfaces are used.
"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

import agentctl_core
from agentctl_core import builtin
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import NotFound
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins.contrib import PluginsCore
from agentctl_core.testing import plugins

GOOD = """
from agentctl_core.kernel.contrib import CliCommand, Policy, Route


class Plugin:
    id = owner = "demo"

    def register(self, api):
        hello = lambda request: {"hello": "demo"}
        route = Route("GET", "/api/x/demo/hello", hello, Policy(role="viewer"))
        api.points.contribute("core.routes", route)
        api.points.contribute("core.cli", CliCommand("demo", "greet", "actl_demo.cli:C"))
"""


@pytest.fixture(autouse=True)
def forget_plugins(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield
    for name in [n for n in sys.modules if n.startswith("actl_")]:
        del sys.modules[name]


@pytest.fixture
def loader(monkeypatch: pytest.MonkeyPatch) -> None:
    """The built-ins plus the trees of `[plugins] paths`, imported as the loader would."""

    def contributors(*, config: Any, env: Any, backend: str = "real") -> list[Any]:
        found = [*builtin._core(backend, {}), PluginsCore()]
        for root in map(Path, config.get("plugins.paths", [])):
            sys.path.append(str(root / "src"))
            entry = tomllib.loads((root / "plugin.toml").read_text())["entry"]["python"]
            module, _, attribute = entry.partition(":")
            found.append(getattr(importlib.import_module(module), attribute)())
        return found

    monkeypatch.setattr(builtin, "contributors", contributors)


def stand_in(monkeypatch: pytest.MonkeyPatch, name: str, **members: Any) -> None:
    module = ModuleType(f"agentctl_core.plugins.{name}")
    vars(module).update(members)
    package = importlib.import_module("agentctl_core.plugins")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(package, name, module, raising=False)


def lint_answering(monkeypatch: pytest.MonkeyPatch, *problems: tuple[str, str]) -> list[str]:
    seen: list[str] = []

    def check(paths: Paths, settings: Any, target: str) -> dict:
        assert paths.home == Path(os.environ["ACTL_HOME"])
        assert not settings.get("plugins.paths")
        seen.append(target)
        found = [{"level": level, "text": text} for level, text in problems]
        return {"ok": not found, "problems": found, "boot": []}

    stand_in(monkeypatch, "lint", check=check)
    return seen


def test_make_tree_writes_the_manifest_and_the_package(tmp_path: Path) -> None:
    root = plugins.make_tree(
        tmp_path / "t",
        "two-words",
        requires={"other": ">=0.2"},
        python=["httpx>=0.27"],
        commands=["tmux", {"name": "rclone", "reason": 'to "sync"', "optional": True}],
        version="1.2.3",
        node="contributor = None\n",
    )
    found = tomllib.loads((root / "plugin.toml").read_text())
    assert (found["manifest"], found["id"], found["name"]) == (1, "two-words", "Two Words")
    assert found["version"] == "1.2.3"
    assert found["requires"] == {"core": ">=1,<2", "other": ">=0.2"}
    assert found["python"]["dependencies"] == ["httpx>=0.27"]
    assert found["system"]["commands"][1] == {
        "name": "rclone",
        "reason": 'to "sync"',
        "optional": True,
    }
    assert found["entry"] == {
        "python": "actl_two_words:contributor",
        "node": "actl_two_words.node:contributor",
    }
    package = root / "src" / "actl_two_words"
    assert sorted(p.name for p in package.iterdir()) == ["__init__.py", "node.py", "plugin.py"]
    assert (root / "LICENSE").is_file()


def test_home_with_names_the_trees_in_the_configuration(tmp_path: Path) -> None:
    trees = [plugins.make_tree(tmp_path / n, n) for n in ("one", "two")]
    home = plugins.home_with(trees, tmp_path / "home2")
    assert home == tmp_path / "home2"
    settings = config.load(Paths.from_env({"ACTL_HOME": str(home)}))
    assert settings.get("plugins.paths") == [str(t) for t in trees]
    assert plugins.home_with(trees[0]) != plugins.home_with(trees[0])


def test_home_with_linked_writes_lock_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = plugins.make_tree(tmp_path / "t", "demo")
    put: list[tuple[str, dict]] = []
    stand_in(monkeypatch, "lock", put=lambda paths, ident, new: put.append((ident, new)))
    stand_in(monkeypatch, "manifest", read=lambda root: SimpleNamespace(id="demo", version="0.1.0"))
    home = plugins.home_with(tree, linked=True)
    ((ident, entry),) = put
    assert ident == "demo"
    assert entry["source"] == {"kind": "linked", "path": str(tree)}
    assert entry["enabled"] and entry["commit"] is None and entry["version"] == "0.1.0"
    assert not (home / "config" / "config.d").exists()


def test_boot_with_boots_the_tree_and_restores_the_environment(tmp_path: Path, loader) -> None:
    before = os.environ["ACTL_HOME"]
    booted = plugins.boot_with(plugins.make_tree(tmp_path / "t", "demo"), home=tmp_path / "h")
    assert os.environ["ACTL_HOME"] == before
    assert booted.paths.home == tmp_path / "h"
    assert plugins.report_of(booted, "demo").status == "ok"
    with pytest.raises(NotFound):
        plugins.report_of(booted, "absent")


def test_a_second_tree_with_the_same_id_gets_its_own_code(tmp_path: Path, loader) -> None:
    bad = "class Plugin:\n    id = owner = 'demo'\n    def register(self, api):\n        {}\n"
    first = plugins.make_tree(tmp_path / "a", "demo", body=bad.format("pass"))
    second = plugins.make_tree(tmp_path / "b", "demo", body=bad.format("raise ValueError('no')"))
    assert plugins.report_of(plugins.boot_with(first), "demo").status == "ok"
    entry = plugins.report_of(plugins.boot_with(second), "demo")
    assert (entry.status, entry.reason) == ("failed", "no")


def test_contract_of_a_good_plugin_is_empty(
    tmp_path: Path, loader, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = lint_answering(monkeypatch, ("warning", "no README.md"))
    tree = plugins.make_tree(tmp_path / "t", "demo", body=GOOD)
    assert plugins.contract(tree) == []
    assert seen == [str(tree)]


def test_contract_reports_a_route_outside_its_own_paths(
    tmp_path: Path, loader, monkeypatch: pytest.MonkeyPatch
) -> None:
    lint_answering(monkeypatch)
    body = GOOD.replace("/api/x/demo/hello", "/api/hello")
    (problem,) = plugins.contract(plugins.make_tree(tmp_path / "t", "demo", body=body))
    assert "must be under /api/x/demo/" in problem


def test_contract_takes_a_free_command_word_and_reports_a_taken_one(
    tmp_path: Path, loader, monkeypatch: pytest.MonkeyPatch
) -> None:
    lint_answering(monkeypatch)
    free = GOOD.replace('"demo", "greet"', '"other", "greet"')
    assert plugins.contract(plugins.make_tree(tmp_path / "free", "demo", body=free)) == []
    taken = GOOD.replace('"demo", "greet"', '"ls", "greet"')
    problems = plugins.contract(plugins.make_tree(tmp_path / "taken", "demo", body=taken))
    assert problems and "ls" in problems[0]


def test_contract_reports_the_linter_and_a_missing_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lint_answering(monkeypatch, ("error", "plugin.toml is missing"))
    assert plugins.contract(tmp_path) == ["plugin.toml is missing"]


def test_git_repo_commits_the_tree(tmp_path: Path) -> None:
    tree = plugins.make_tree(tmp_path / "t", "demo")
    (tree / "src" / "actl_demo" / "__pycache__").mkdir()
    (tree / "src" / "actl_demo" / "__pycache__" / "x.pyc").write_bytes(b"x")
    bare = tmp_path / "demo.git"
    first = plugins.git_repo(tree, bare)

    def git(*args: str) -> str:
        command = ["git", f"--git-dir={bare}", *args]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout

    assert git("rev-parse", "main").strip() == first
    names = git("ls-tree", "-r", "--name-only", first).split()
    assert "plugin.toml" in names and not any("__pycache__" in n for n in names)
    (tree / "README.md").write_text("more\n")
    second = plugins.git_repo(tree, bare)
    assert git("rev-parse", f"{second}^").strip() == first
    assert not (tree / ".git").exists()


def test_fixture_server_is_paired_as_owner(tmp_path: Path) -> None:
    tree = plugins.make_tree(tmp_path / "t", "demo")
    with plugins.fixture_server(tree, home=tmp_path / "h") as server:
        found = server.session.get("/api/session")
        assert found.status == 200 and found.json()["role"] == "owner", found.body
    assert server.process.poll() is not None


def test_the_helpers_with_the_real_loader(tmp_path: Path) -> None:
    tree = plugins.make_tree(tmp_path / "t", "demo", body=GOOD)
    assert plugins.contract(tree) == []
    with plugins.fixture_server(tree) as server:
        assert server.session.get("/api/x/demo/hello").json() == {"hello": "demo"}


def test_the_contributor_adds_the_command_and_the_service(tmp_path: Path) -> None:
    paths, settings = Paths.from_env(), config.Config()
    manager = object()
    booted = boot([CorePoints(), PluginsCore(manager)], paths=paths, config=settings)
    command = booted.points.get("core.cli", "plugin")
    assert command.target == "agentctl_core.cli.plugin:COMMAND"
    assert command.inside_agent == "allow"
    assert booted.services.require("core.plugins", ">=1,<2") is manager
    bare = boot([CorePoints(), PluginsCore()], paths=paths, config=settings)
    assert bare.services.get("core.plugins") is None


def test_registering_the_contributor_needs_only_the_standard_library() -> None:
    code = (
        "import sys; before = set(sys.modules)\n"
        "import agentctl_core.plugins.contrib\n"
        "extra = {m.partition('.')[0] for m in set(sys.modules) - before}\n"
        "print(sorted(extra - set(sys.stdlib_module_names) - {'agentctl_core'}))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(agentctl_core.__file__).parents[1])}
    command = [sys.executable, "-P", "-c", code]
    done = subprocess.run(command, env=env, check=True, capture_output=True, text=True)
    assert done.stdout.strip() == "[]"


def test_contract_boots_the_trees_a_plugin_requires_beside_it(tmp_path: Path) -> None:
    other = plugins.make_tree(tmp_path / "other", "other")
    tree = plugins.make_tree(tmp_path / "t", "demo", requires={"other": ">=0.1"})
    assert plugins.contract(tree) != []
    assert plugins.contract(tree, beside=other) == []
    assert plugins.contract(tree, beside=[other]) == []
