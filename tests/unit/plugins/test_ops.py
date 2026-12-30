"""plugins.ops: link, enable, disable and remove."""

from __future__ import annotations

import importlib
import importlib.util
import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.kernel import config as configs
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import lock, ops


def make_tree(root: Path, ident: str, *, requires: dict | None = None, extra: str = "") -> Path:
    tree = root / f"actl-{ident}"
    package = tree / "src" / f"actl_{ident.replace('-', '_')}"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        f"class Plugin:\n    id = owner = {ident!r}\n\n"
        "    def register(self, api):\n        pass\n\n\n"
        "def contributor():\n    return Plugin()\n"
    )
    (tree / "LICENSE").write_text("stub\n")
    needs = "".join(f'{key} = "{value}"\n' for key, value in (requires or {}).items())
    (tree / "plugin.toml").write_text(
        f'manifest = 1\nid = "{ident}"\nname = "{ident.title()}"\nversion = "0.1.0"\n'
        'description = "A test plugin."\nlicense = "AGPL-3.0-or-later"\n'
        f'[requires]\ncore = ">=1,<2"\n{needs}'
        f'[entry]\npython = "{package.name}:contributor"\n{extra}'
    )
    return tree


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    paths = Paths.from_env()

    def config(text: str = "") -> configs.Config:
        paths.config_dir.mkdir(parents=True, exist_ok=True)
        paths.config_file.write_text(text)
        return configs.load(paths)

    def add(ident: str, **how: object) -> None:
        tree = make_tree(tmp_path / "trees", ident, **how)
        ops.link(paths, config(), tree, yes=True)

    return SimpleNamespace(
        paths=paths,
        config=config,
        add=add,
        lock=lambda: lock.read(paths),
        enabled=lambda ident: lock.read(paths)["plugins"][ident]["enabled"],
        trees=tmp_path / "trees",
    )


def refused(code: str, call, *args: object, **kwargs: object) -> Refused:
    with pytest.raises(Refused) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code, caught.value
    return caught.value


NOTICE_EXTRA = """
[python]
dependencies = ["httpx>=0.27"]
[system]
commands = [{name = "no-such-program", reason = "to sync files"}]
services = [{name = "Lamp hub", reason = "to switch lamps", setting = "url"}]
[uses]
network = ["api.example.com"]
"""


def test_link_writes_a_linked_entry_and_shows_the_notice(env, capsys) -> None:
    tree = make_tree(env.trees, "mine", extra=NOTICE_EXTRA)
    done = ops.link(env.paths, env.config(), tree, yes=True, force=True)

    assert (done["added"], done["restart"]) == ("mine", False)
    entry = env.lock()["plugins"]["mine"]
    assert entry["source"] == {"kind": "linked", "path": str(tree)}
    assert (entry["commit"], entry["enabled"], entry["version"]) == (None, True, "0.1.0")
    lines = done["notice"]["lines"]
    assert lines[:2] == [
        'Plugin mine "Mine" 0.1.0',
        f"Source:   linked {tree} (not pinned: loads whatever is in that directory)",
    ]
    text = "\n".join(lines)
    for part in (
        "Requires: core >=1,<2",
        "Python:   httpx>=0.27",
        "Commands: missing: no-such-program (to sync files)",
        "Services: Lamp hub (to switch lamps; needs setting url)",
        "Uses, as its author says (not checked or enforced): network: api.example.com",
        "Warning:  Missing command: no-such-program (to sync files)",
        "A plugin is code that runs as you, with all your rights:",
    ):
        assert part in text
    assert text in capsys.readouterr().err


def test_link_asks_first(env, monkeypatch, capsys) -> None:
    tree = make_tree(env.trees, "mine")
    error = refused("confirm_required", ops.link, env.paths, env.config(), tree, yes=False)
    assert "use --yes" in str(error) and "\n" not in str(error)
    assert "with all your rights" in capsys.readouterr().err
    assert "with all your rights" in "\n".join(error.extra["notice"]["lines"])

    for answer, installed in (("n\n", False), ("y\n", True)):
        stdin = io.StringIO(answer)
        stdin.isatty = lambda: True
        monkeypatch.setattr(sys, "stdin", stdin)
        if installed:
            ops.link(env.paths, env.config(), tree, yes=False)
        else:
            refused("confirm_required", ops.link, env.paths, env.config(), tree, yes=False)
        assert ("mine" in env.lock()["plugins"]) is installed


def test_link_refuses_a_second_copy_a_missing_requirement_and_a_missing_command(env) -> None:
    env.add("mine")
    tree = make_tree(env.trees / "other", "mine")
    refused("plugin_conflict", ops.link, env.paths, env.config(), tree, yes=True)

    tree = make_tree(env.trees, "lamp", requires={"homebox": ""})
    error = refused("missing_prereq", ops.link, env.paths, env.config(), tree, yes=True)
    assert "homebox, which is not installed" in str(error)

    extra = '[system]\ncommands = ["no-such-program"]\n'
    tree = make_tree(env.trees, "sync", extra=extra)
    refused("missing_prereq", ops.link, env.paths, env.config(), tree, yes=True)
    assert sorted(env.lock()["plugins"]) == ["mine"]


def test_link_refuses_an_id_that_config_paths_has_and_writes_nothing(env) -> None:
    nixed = make_tree(env.trees / "nix", "twin")
    config = env.config(f'[plugins]\npaths = ["{nixed.parent}"]\n')
    tree = make_tree(env.trees, "twin")
    error = refused("plugin_conflict", ops.link, env.paths, config, tree, yes=True)
    assert str(nixed) in str(error)
    assert not (env.paths.plugins_dir / "lock.json").exists()


def test_link_refuses_modules_beside_the_package(env) -> None:
    tree = make_tree(env.trees, "mine")
    (tree / "src" / "json.py").write_text("")
    error = refused("bad_request", ops.link, env.paths, env.config(), tree, yes=True)
    assert "src/ may hold only actl_mine, not json.py" in str(error)
    assert not (env.paths.plugins_dir / "lock.json").exists()


def test_a_lock_without_overrides_still_works(env) -> None:
    env.add("mine")
    data = json.loads((env.paths.plugins_dir / "lock.json").read_text())
    del data["overrides"]
    (env.paths.plugins_dir / "lock.json").write_text(json.dumps(data))
    assert ops.disable(env.paths, env.config(), ["mine"])["changed"] == ["mine"]
    assert ops.remove(env.paths, env.config(), "mine")["removed"] == "mine"


def test_disable_and_enable_follow_requirements(env) -> None:
    env.add("base")
    env.add("middle", requires={"base": ""})
    env.add("top", requires={"middle": ""})

    error = refused("dependants", ops.disable, env.paths, env.config(), ["base"])
    assert error.extra["dependants"] == ["middle", "top"]
    assert env.enabled("base")
    done = ops.disable(env.paths, env.config(), ["base"], cascade=True)
    assert sorted(done["changed"]) == ["base", "middle", "top"]

    error = refused("missing_prereq", ops.enable, env.paths, env.config(), ["top"])
    assert "requires middle, which is disabled" in str(error)
    assert not env.enabled("top")
    done = ops.enable(env.paths, env.config(), ["top"], cascade=True)
    assert sorted(done["changed"]) == ["base", "middle", "top"]
    assert ops.enable(env.paths, env.config(), ["top"]) == {"changed": [], "restart": False}


def test_naming_both_needs_no_cascade(env) -> None:
    env.add("base")
    env.add("top", requires={"base": ""})
    ops.disable(env.paths, env.config(), ["top", "base"])
    assert ops.enable(env.paths, env.config(), ["top", "base"])["changed"] == ["top", "base"]


def test_enable_checks_commands_unless_forced(env) -> None:
    extra = '[system]\ncommands = [{name = "no-such-program", reason = "to sync"}]\n'
    tree = make_tree(env.trees, "sync", extra=extra)
    ops.link(env.paths, env.config(), tree, yes=True, force=True)
    ops.disable(env.paths, env.config(), ["sync"])

    error = refused("missing_prereq", ops.enable, env.paths, env.config(), ["sync"])
    assert "no-such-program (to sync)" in str(error)
    assert ops.enable(env.paths, env.config(), ["sync"], force=True)["changed"] == ["sync"]


def test_unknown_ids_and_config_disabled(env) -> None:
    with pytest.raises(NotFound):
        ops.enable(env.paths, env.config(), ["nothing"])
    with pytest.raises(NotFound):
        ops.disable(env.paths, env.config(), ["nothing"])
    env.add("mine")
    config = env.config('[plugins]\ndisabled = ["mine"]\n')
    error = refused("bad_request", ops.enable, env.paths, config, ["mine"])
    assert str(env.paths.config_file) in str(error)


def test_trial_sees_the_candidate_and_a_failure_changes_nothing(env) -> None:
    env.add("mine")
    ops.disable(env.paths, env.config(), ["mine"])
    seen = []

    def trial(path: Path, concerns: set[str]) -> dict:
        assert concerns == {"mine"}
        seen.append((path, json.loads(path.read_text())["plugins"]["mine"]["enabled"]))
        return {"ok": False, "reason": "it stopped the process: exit 9"}

    error = refused("trial_failed", ops.enable, env.paths, env.config(), ["mine"], trial=trial)
    assert "exit 9" in str(error)
    assert not env.enabled("mine")
    [(path, candidate_enabled)] = seen
    assert candidate_enabled and not path.exists()
    ops.enable(env.paths, env.config(), ["mine"], trial=lambda path, concerns: {"ok": True})
    assert env.enabled("mine")


def _git_entry(env, ident: str, commits: tuple[str, ...]) -> Path:
    def change(data: dict) -> dict:
        source = {"kind": "git", "url": "https://example.com/actl-x.git", "ref": ""}
        data["plugins"][ident] = {
            "source": source,
            "commit": commits[0],
            "tree": "sha256:0",
            "version": "0.1.0",
            "enabled": True,
        }
        return data

    importlib.import_module("agentctl_core.plugins.lock").store(env.paths).update(change)
    directory = env.paths.plugins_dir / ident
    for name in ("repo.git", *(commit[:12] for commit in commits)):
        sub = directory / name / "src"
        sub.mkdir(parents=True)
        (sub / "file").write_text("x")
        os.chmod(sub / "file", 0o444)
        os.chmod(sub, 0o555)
    return directory


def test_remove_keeps_the_tree_the_server_has_loaded(env) -> None:
    used, old = "a" * 40, "b" * 40
    directory = _git_entry(env, "pinned", (used, old))
    running = {"pid": os.getpid(), "plugins": {"pinned": {"commit": used}}}
    JsonStore(env.paths.state_dir / "web.json").write(running)

    done = ops.remove(env.paths, env.config(), "pinned")
    left = [p.name for p in directory.iterdir()]
    # writable again, or whoever cleans up the test directory cannot delete the kept tree
    os.chmod(directory / used[:12] / "src", 0o755)

    assert done == {"removed": "pinned", "kept": [used[:12]], "purged": False, "restart": True}
    assert left == [used[:12]]
    assert "pinned" not in env.lock()["plugins"]


def test_remove_never_follows_a_symlink(env, tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x")
    directory = _git_entry(env, "pinned", ("a" * 40,))
    (directory / "link").symlink_to(outside)

    ops.remove(env.paths, env.config(), "pinned")
    assert not directory.exists() and (outside / "keep").exists()


def test_remove_never_follows_a_linked_plugin_directory(env, tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x")
    source = {"kind": "git", "url": "https://example.com/actl-x.git", "ref": ""}
    entry = {"source": source, "commit": "a" * 40, "tree": "sha256:0", "enabled": True}
    lock.update(env.paths, lambda data: {**data, "plugins": {"pinned": entry}})
    directory = env.paths.plugins_dir / "pinned"
    directory.symlink_to(outside)

    ops.remove(env.paths, env.config(), "pinned")
    assert not directory.is_symlink() and (outside / "keep").exists()


def test_remove_takes_only_plugin_ids(env) -> None:
    with pytest.raises(ActlError) as caught:
        ops.remove(env.paths, env.config(), "../state")
    assert caught.value.code == "manifest"


def test_remove_with_dependants_and_purge(env) -> None:
    env.add("base")
    env.add("top", requires={"base": ""})
    state = env.paths.plugin_state_dir / "base"
    state.mkdir(parents=True)
    (state / "notes.json").write_text("{}")
    settings = JsonStore(env.paths.state_dir / "settings.json")
    settings.write({"items": {"base": {"a": 1}, "top": {"b": 2}}})

    refused("dependants", ops.remove, env.paths, env.config(), "base")
    config = env.config("[plugins.base]\na = 2\n")
    done = ops.remove(env.paths, config, "base", purge=True, cascade=True)

    assert done["purged"] and "[plugins.base]" in done["config"]
    assert not state.exists() and settings.read()["items"] == {"top": {"b": 2}}
    assert not env.enabled("top") and "base" not in env.lock()["plugins"]
    assert (env.trees / "actl-base" / "plugin.toml").exists()  # a linked directory stays


def test_remove_leaves_config_plugins_to_the_config(env) -> None:
    tree = make_tree(env.trees, "nixed")
    config = env.config(f'[plugins]\npaths = ["{tree}"]\n')
    error = refused("bad_request", ops.remove, env.paths, config, "nixed")
    assert f"[plugins] paths in {env.paths.config_file}" in str(error)

    assert ops.disable(env.paths, config, ["nixed"])["changed"] == ["nixed"]
    assert env.lock()["overrides"] == {"nixed": {"enabled": False}}
    assert ops.enable(env.paths, config, ["nixed"])["changed"] == ["nixed"]


def _checking(env, marker):
    """A plugin whose [system] command check leaves `marker` when it runs."""
    check = f'["sh", "-c", "touch {marker}"]'
    extra = f'[system]\ncommands = [{{name = "sh", reason = "to test", check = {check}}}]\n'
    return make_tree(env.trees, "mine", extra=extra)


def test_a_check_runs_only_after_agreement(env, monkeypatch, tmp_path) -> None:
    marker = tmp_path / "checked"
    tree = _checking(env, marker)
    refused("confirm_required", ops.link, env.paths, env.config(), tree, yes=False)
    stdin = io.StringIO("n\n")
    stdin.isatty = lambda: True
    monkeypatch.setattr(sys, "stdin", stdin)
    refused("confirm_required", ops.link, env.paths, env.config(), tree, yes=False)
    assert not marker.exists()

    ops.link(env.paths, env.config(), tree, yes=True)
    assert marker.exists()


def test_the_packages_of_an_enabled_plugin_are_tried_and_written(env, monkeypatch) -> None:
    from agentctl_core.plugins import pydeps, pyenv

    env.add("mine", extra='[python]\ndependencies = ["packaging"]\n')
    ops.disable(env.paths, env.config(), ["mine"])
    lock.update(env.paths, lambda data: {**data, "python": {}})
    value = {
        "key": pyenv.key(["packaging"]),
        "dir": None,
        "requirements": ["packaging"],
        "resolved": [],
        "by_plugin": {"mine": ["packaging"]},
    }
    planned, tried = [], []

    def plan(paths, config, enabled):
        planned.append([m.id for m in enabled])
        return value

    def trial(path, concerns):
        tried.append(json.loads(path.read_text())["python"])
        return {"ok": True}

    monkeypatch.setattr(pydeps, "plan", plan)
    ops.enable(env.paths, env.config(), ["mine"], trial=trial)

    assert (planned, tried, env.lock()["python"]) == ([["mine"]], [value], value)
