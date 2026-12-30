"""`actl plugin`: the answers of each subcommand, and who may run which."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

import agentctl_core.plugins
from agentctl_core.agents import rails
from agentctl_core.cli import main
from agentctl_core.kernel import config as configs
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.contrib import CliCommand
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths


def _sibling() -> ModuleType:
    """The tree writer of the ops tests."""
    path = Path(__file__).resolve().parents[1] / "plugins" / "test_ops.py"
    spec = importlib.util.spec_from_file_location("actl_ops_test_helpers", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helpers = _sibling()


class Command:
    id = "test.plugin-cli"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api) -> None:
        target = "agentctl_core.cli.plugin:COMMAND"
        api.points.contribute("core.cli", CliCommand("plugin", "plugins", target))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    # The tests may run inside an agent: the caller is a person unless ACTL_AGENT says otherwise.
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    paths = Paths.from_env()
    booted = boot([CorePoints(), Command()], paths=paths, config=configs.load(paths))

    def run(*argv: str) -> SimpleNamespace:
        out, err = io.StringIO(), io.StringIO()
        status = main.run(["plugin", *argv], booted, out, err)
        return SimpleNamespace(status=status, out=out.getvalue(), err=err.getvalue())

    def answer(*argv: str) -> dict:
        done = run(*argv, "--json")
        assert done.status == 0, done.err
        return json.loads(done.out)

    return SimpleNamespace(run=run, answer=answer, paths=paths, trees=tmp_path / "trees")


def error(done: SimpleNamespace) -> tuple[int, str]:
    return done.status, json.loads(done.err)["code"]


def test_add_ls_info_disable_enable_remove(env, capsys) -> None:
    tree = helpers.make_tree(env.trees, "mine")
    added = env.answer("add", str(tree), "--yes")
    assert set(added) == {"added", "notice", "restart"}
    assert added["notice"]["source"] == {"kind": "linked", "path": str(tree)}
    assert capsys.readouterr().err == ""  # --json: the notice is in the answer

    listed = env.answer("ls")
    assert set(listed) == {"plugins", "running", "safe", "safe_reason"}
    assert [(p["id"], p["state"]) for p in listed["plugins"]] == [("mine", "ok")]
    text = env.run("ls").out
    assert text.split() == ["mine", "0.1.0", "ok", "linked", str(tree)]

    info = env.answer("info", "mine", "--check")
    assert info["id"] == "mine" and info["root"] == str(tree)
    assert info["manifest"]["id"] == "mine"
    assert f"Source: linked {tree}" in env.run("info", "mine").out

    assert env.answer("disable", "mine") == {"changed": ["mine"], "restart": False}
    assert [p["state"] for p in env.answer("ls")["plugins"]] == ["disabled"]
    assert env.run("ls").out.split()[:3] == ["mine", "0.1.0", "disabled"]
    assert env.run("enable", "mine").out == "enabled mine\n"

    removed = env.answer("remove", "mine", "--yes")
    assert removed == {"removed": "mine", "kept": [], "purged": False, "restart": False}
    assert env.run("ls").out == "no plugins\n"


def test_add_takes_relative_paths_and_prints_the_notice(env, monkeypatch, capsys) -> None:
    helpers.make_tree(env.trees, "mine")
    monkeypatch.chdir(env.trees)
    done = env.run("add", "./actl-mine", "--yes")
    assert done.status == 0 and done.out == "added mine 0.1.0 (linked)\n"
    assert "with all your rights" in capsys.readouterr().err


def test_add_without_yes_and_without_a_terminal(env, capsys) -> None:
    tree = helpers.make_tree(env.trees, "mine")
    done = env.run("add", str(tree))
    assert done.status == 3 and done.err.endswith("use --yes\n")
    shown = capsys.readouterr().err
    assert "with all your rights:" in shown
    assert error(env.run("add", str(tree), "--json")) == (3, "confirm_required")
    assert env.answer("ls")["plugins"] == []


def test_remove_asks(env, monkeypatch) -> None:
    env.answer("add", str(helpers.make_tree(env.trees, "mine")), "--yes")
    assert error(env.run("remove", "mine", "--json")) == (3, "confirm_required")
    terminal = io.StringIO("n\n")
    terminal.isatty = lambda: True
    monkeypatch.setattr(sys, "stdin", terminal)
    assert env.run("remove", "mine").status == 1
    assert [p["id"] for p in env.answer("ls")["plugins"]] == ["mine"]


def test_refusals_keep_their_codes(env) -> None:
    for argv in (["enable", "nothing"], ["info", "nothing"], ["remove", "nothing", "--yes"]):
        assert error(env.run(*argv, "--json")) == (4, "not_found"), argv
    assert env.run().status == 2
    assert error(env.run("add", "./x", "--ref", "v1", "--json")) == (2, "bad_request")


MUTATING = [
    ["add", "./somewhere", "--yes"],
    ["enable", "mine"],
    ["disable", "mine"],
    ["update"],
    ["rollback", "mine"],
    ["remove", "mine", "--yes"],
    ["sync"],
    ["push", "mine", "box1"],
]


@pytest.mark.parametrize("argv", MUTATING, ids=lambda argv: argv[0])
def test_an_agent_may_not_change_plugins(env, monkeypatch, argv: list[str]) -> None:
    monkeypatch.setenv("ACTL_AGENT", "claude-0123abcd")
    done = env.run(*argv, "--json")
    assert error(done) == (3, "inside_agent")
    assert f"`actl plugin {argv[0]}`" in done.err


def test_an_agent_may_look(env, monkeypatch) -> None:
    monkeypatch.setenv("ACTL_AGENT", "claude-0123abcd")
    assert env.answer("ls")["plugins"] == []


RUNNERS = [
    (["add", "https://example.com/actl-x.git"], "installcmd"),
    (["add", "sample"], "installcmd"),
    (["update", "mine", "--check"], "installcmd"),
    (["rollback", "mine", "--to", "abcdef1"], "installcmd"),
    (["sync"], "pydeps"),
    (["search", "lamp"], "index"),
    (["push", "mine", "box1", "--yes"], "push"),
]


@pytest.mark.parametrize(("argv", "module"), RUNNERS)
def test_the_runners_take_over(env, monkeypatch, argv: list[str], module: str) -> None:
    name = f"agentctl_core.plugins.{module}"
    stand = ModuleType(name)
    command = {"add": "add", "update": "update", "rollback": "rollback"}.get(argv[0], argv[0])
    seen = []
    setattr(stand, f"cmd_{command}", lambda args, out: seen.append(args.sub) or 0)
    monkeypatch.setitem(sys.modules, name, stand)
    assert env.run(*argv).status == 0
    assert seen == [argv[0]]


def test_check_and_new(env, monkeypatch) -> None:
    lint, scaffold = ModuleType("lint"), ModuleType("scaffold")
    problems = [{"level": "error", "text": "no LICENSE"}]
    lint.check = lambda paths, config, target: {"ok": not target, "problems": problems, "boot": []}
    scaffold.new = lambda ident, directory: {"dir": f"/x/actl-{ident}", "files": ["plugin.toml"]}
    for name, module in (("lint", lint), ("scaffold", scaffold)):
        monkeypatch.setitem(sys.modules, f"agentctl_core.plugins.{name}", module)
        monkeypatch.setattr(agentctl_core.plugins, name, module, raising=False)

    assert env.answer("check")["ok"] is True
    done = env.run("check", "mine")
    assert done.status == 1 and done.out == "error: no LICENSE\nnot ok\n"
    assert env.answer("new", "demo") == {"dir": "/x/actl-demo", "files": ["plugin.toml"]}


def test_no_command_imports_a_plugin(tmp_path: Path) -> None:
    for name in ("contrib", "loader"):
        pytest.importorskip(f"agentctl_core.plugins.{name}")
    tree = helpers.make_tree(tmp_path, "crash")
    (tree / "src" / "actl_crash" / "__init__.py").write_text("import os\nos._exit(9)\n")
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text(f'[plugins]\npaths = ["{tree}"]\n')
    for argv in (["plugin", "ls"], ["--version"], ["hook", "claude", "Stop"]):
        done = subprocess.run(
            [sys.executable, "-m", "agentctl_core", *argv],
            env=os.environ.copy(),
            input="{}",
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert done.returncode == 0, (argv, done.stderr)
