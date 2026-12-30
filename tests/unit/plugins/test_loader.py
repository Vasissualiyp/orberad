"""The loader: discovery, prerequisites and the guard around every plugin's code."""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
import threading
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from orberad import INTERFACE_VERSION
from orberad.kernel import selfcmd
from orberad.kernel.boot import Booted, boot
from orberad.kernel.config import Config
from orberad.kernel.paths import Paths
from orberad.kernel.store import JsonStore
from orberad.plugins import loader


@pytest.fixture(autouse=True)
def clean_imports(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.setattr(sys, "orberad_test_log", [], raising=False)
    yield
    for name in [n for n in sys.modules if n.startswith("orberad_")]:
        del sys.modules[name]
    importlib.invalidate_caches()


def plugin_code(plugin_id: str, *, owner: str = "", register: str = "pass") -> str:
    return f"""
import sys

class Plugin:
    id = "{plugin_id}"
    owner = "{owner or plugin_id}"

    def register(self, api):
        sys.orberad_test_log.append("{plugin_id}")
        {register}

def contributor():
    return Plugin()
"""


def make_tree(
    root: Path,
    plugin_id: str,
    *,
    code: str | None = None,
    version: str = "0.1.0",
    core: str = ">=1,<2",
    requires: dict[str, str] | None = None,
    python: list[str] | None = None,
    system: str = "",
    node: str = "",
) -> Path:
    package = "orberad_" + plugin_id.replace("-", "_")
    tree = root / plugin_id
    (tree / "src" / package).mkdir(parents=True)
    needs = "".join(f'{k} = "{v}"\n' for k, v in (requires or {}).items())
    node_line = f'node = "{package}:contributor"\n' if node else ""
    (tree / "plugin.toml").write_text(
        f'manifest = 1\nid = "{plugin_id}"\nname = "{plugin_id.title()}"\nversion = "{version}"\n'
        f'description = "A test plugin."\nlicense = "AGPL-3.0-or-later"\n'
        f'[requires]\ncore = "{core}"\n{needs}'
        f"[python]\ndependencies = {json.dumps(python or [])}\n{system}"
        f'[entry]\npython = "{package}:contributor"\n{node_line}'
    )
    text = plugin_code(plugin_id) if code is None else code
    (tree / "src" / package / "__init__.py").write_text(text)
    return tree


def config(*paths: Path, **plugins) -> Config:
    return Config({"plugins": {"paths": [str(p) for p in paths], **plugins}})


def write_lock(paths: Paths, plugins: dict, **rest) -> Path:
    path = paths.plugins_dir / "lock.json"
    JsonStore(path).write({"plugins": plugins, "overrides": {}, "python": {}, **rest})
    return path


def linked(tree: Path, *, enabled: bool = True) -> dict:
    source = {"kind": "linked", "path": str(tree)}
    return {"source": source, "commit": None, "enabled": enabled, "version": "0.1.0"}


def states(found: list[loader.Found]) -> dict[str, tuple[str, str]]:
    return {f.id: (f.state, f.reason) for f in found}


def start(conf: Config, **kw) -> tuple[Booted, dict[str, tuple[str, str]]]:
    paths = Paths.from_env()
    result = loader.load(paths, conf, **kw)
    booted = boot(result.contributors, paths=paths, config=conf)
    return booted, {e.id: (e.status, e.reason) for e in booted.report}


def test_config_paths_take_a_tree_or_a_directory_of_trees(tmp_path: Path) -> None:
    one = make_tree(tmp_path / "a", "one")
    make_tree(tmp_path / "many", "three")
    make_tree(tmp_path / "many", "two")
    (tmp_path / "many" / "notes").mkdir()
    conf = config(one, tmp_path / "many", tmp_path / "gone")
    found = loader.discover(Paths.from_env(), conf)
    assert [f.id for f in found] == ["one", "three", "two", str(tmp_path / "gone")]
    assert [f.state for f in found] == ["load", "load", "load", "blocked"]
    assert found[0].source == {"kind": "config", "path": str(one)}
    assert not any(n.startswith("orberad_") for n in sys.modules)


def test_an_override_disables_a_config_plugin(tmp_path: Path) -> None:
    paths = Paths.from_env()
    write_lock(paths, {}, overrides={"one": {"enabled": False}})
    found = loader.discover(paths, config(make_tree(tmp_path, "one")))
    assert states(found) == {"one": ("disabled", "disabled")}
    assert not found[0].enabled


def test_the_same_id_twice_is_a_conflict_naming_both(tmp_path: Path) -> None:
    first, second = make_tree(tmp_path / "a", "one"), make_tree(tmp_path / "b", "one")
    paths = Paths.from_env()
    write_lock(paths, {"one": linked(first)})
    found = loader.discover(paths, config(second))
    assert [f.state for f in found] == ["conflict", "conflict"]
    assert found[0].reason == f"one is installed twice: {first} and {second}; remove one"


def test_disabled_in_config_wins_over_an_enabled_lock_entry(tmp_path: Path) -> None:
    paths = Paths.from_env()
    write_lock(paths, {"one": linked(make_tree(tmp_path, "one"))})
    found = loader.discover(paths, config(disabled=["one"]))
    assert states(found) == {"one": ("disabled", "disabled in config")}


def test_a_git_entry_needs_its_tree_and_marker(tmp_path: Path) -> None:
    paths = Paths.from_env()
    commit = "0123456789abcdef" * 2 + "01234567"
    tree = make_tree(paths.plugins_dir / "src", "one")
    target = paths.plugins_dir / "one" / commit[:12]
    target.parent.mkdir(parents=True)
    tree.rename(target)
    source = {"kind": "git", "url": "https://example.com/one.git", "ref": ""}
    entry = {"source": source, "commit": commit, "tree": "sha256:aa", "enabled": True}
    other = write_lock(paths, {"one": entry})
    missing = loader.discover(paths, config())[0]
    assert missing.state == "blocked"
    assert missing.reason == "files of 0123456789ab are missing; run orberad plugin update one"
    (target / ".orberad-tree").write_text("sha256:aa\n")
    found = loader.discover(paths, config(), lock_path=other)[0]
    assert (found.state, found.root, found.commit) == ("load", target, commit)


def test_an_unreadable_manifest_fails(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, "one")
    (tree / "plugin.toml").write_text("not toml [")
    found = loader.discover(Paths.from_env(), config(tree))
    assert (found[0].id, found[0].state, found[0].manifest) == ("one", "failed", None)
    assert "plugin.toml" in found[0].reason


def test_prerequisites_block_and_cascade(tmp_path: Path) -> None:
    make_tree(tmp_path, "old-core", core=">=9")
    make_tree(tmp_path, "needs-absent", requires={"homebox": ">=0.2,<1"})
    make_tree(tmp_path, "needs-off", requires={"off": ""})
    make_tree(tmp_path, "off")
    make_tree(tmp_path, "needs-newer", requires={"base": ">=1"})
    make_tree(tmp_path, "base")
    make_tree(tmp_path, "a-top", requires={"needs-off": ""})
    found = loader.discover(Paths.from_env(), config(tmp_path, disabled=["off"]))
    got = states(found)
    assert got["old-core"] == ("blocked", f"needs core >=9, this is {INTERFACE_VERSION}")
    absent = "requires homebox >=0.2,<1, which is not installed"
    assert got["needs-absent"] == ("blocked", absent)
    assert got["needs-off"] == ("blocked", "requires off, which is disabled")
    assert got["needs-newer"] == ("blocked", "requires base >=1, which has 0.1.0")
    assert got["a-top"] == ("blocked", "requires needs-off, which is not loaded")
    assert got["base"] == ("load", "")


def test_an_extender_loads_after_the_plugin_it_requires(tmp_path: Path) -> None:
    make_tree(tmp_path, "aaa", requires={"zzz": ""})
    make_tree(tmp_path, "zzz")
    _, report = start(config(tmp_path))
    assert sys.orberad_test_log == ["zzz", "aaa"]
    assert {status for status, _ in report.values()} == {"ok"}


@pytest.mark.parametrize("error", ["KeyboardInterrupt", "SystemExit", "GeneratorExit"])
@pytest.mark.parametrize("where", ["import", "register"])
def test_whatever_a_plugin_raises_fails_it_alone(tmp_path: Path, error: str, where: str) -> None:
    code = f"raise {error}" if where == "import" else plugin_code("bad", register=f"raise {error}")
    make_tree(tmp_path, "bad", code=code)
    make_tree(tmp_path, "good")
    make_tree(tmp_path, "user", requires={"bad": ""})
    _, report = start(config(tmp_path))
    wanted = "interrupted while loading" if error == "KeyboardInterrupt" else error
    assert report["bad"] == ("failed", wanted)
    assert report["good"] == ("ok", "")
    assert report["user"][0] == "skipped"


def test_an_interrupt_in_on_ready_fails_the_plugin(tmp_path: Path) -> None:
    code = plugin_code("one", register="api.on_ready(lambda booted: self.stop())")
    code = code.replace(
        "def register", "def stop(self):\n        raise KeyboardInterrupt\n\n    def register"
    )
    make_tree(tmp_path, "one", code=code)
    _, report = start(config(tmp_path))
    assert report["one"] == ("failed", "on_ready: interrupted while loading")


def test_a_list_of_contributors_shares_the_owner(tmp_path: Path) -> None:
    code = plugin_code("one") + "\ncontributor = [Plugin(), Plugin]\ncontributor[1] = Plugin()\n"
    make_tree(tmp_path, "one", code=code)
    _, report = start(config(tmp_path))
    assert report == {"one": ("ok", "")}
    assert sys.orberad_test_log == ["one", "one"]


def test_another_owner_is_refused(tmp_path: Path) -> None:
    make_tree(tmp_path, "one", code=plugin_code("one", owner="core"))
    _, report = start(config(tmp_path))
    assert report["one"] == ("failed", "owner must be one")
    assert sys.orberad_test_log == []


def test_a_namesake_from_elsewhere_is_refused(tmp_path: Path) -> None:
    make_tree(tmp_path / "trees", "one")
    elsewhere = tmp_path / "elsewhere" / "orberad_one"
    elsewhere.mkdir(parents=True)
    (elsewhere / "__init__.py").write_text(plugin_code("one"))
    sys.path.insert(0, str(elsewhere.parent))
    _, report = start(config(tmp_path / "trees"))
    status, reason = report["one"]
    assert status == "failed"
    assert (
        reason
        == f"orberad_one is imported from {elsewhere / '__init__.py'}, not from the plugin's tree"
    )


def test_modules_beside_the_package_fail_the_plugin_unimported(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, "one")
    (tree / "src" / "json.py").write_text("import sys; sys.orberad_test_log.append('json')\n")
    (tree / "src" / "orberad").mkdir()
    (tree / "src" / "orberad_one.egg-info").mkdir()  # left by an editable install: harmless
    _, report = start(config(tmp_path))
    found = states(loader.last().found)
    assert found["one"] == ("failed", "src/ may hold only orberad_one, not json.py, orberad")
    assert "one" not in report and sys.orberad_test_log == []
    assert str(tree / "src") not in sys.path


def test_the_source_directory_goes_to_the_end_of_the_path_once(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, "one")
    before = list(sys.path)
    start(config(tree))
    loader.load(Paths.from_env(), config(tree))
    assert sys.path == [*before, str(tree / "src")]


def test_a_slow_import_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    warned = threading.Event()
    real = loader._Guarded._still_loading

    def warn(self) -> None:
        real(self)
        warned.set()

    monkeypatch.setattr(loader._Guarded, "_still_loading", warn)
    monkeypatch.setattr(sys, "orberad_test_warned", warned, raising=False)
    make_tree(
        tmp_path, "one", code="import sys\nsys.orberad_test_warned.wait(10)\n" + plugin_code("one")
    )
    start(config(tmp_path, import_warn_s=0.2))
    assert capsys.readouterr().err == (
        "orberad: plugin one is still loading after 0.2 s; to start without it: "
        "orberad plugin disable one, or ORBERAD_SAFE=1\n"
    )


def test_safe_mode_imports_nothing(tmp_path: Path) -> None:
    proof = tmp_path / "imported"
    make_tree(tmp_path / "trees", "one", code=f"open({str(proof)!r}, 'w').close()\n")
    paths = Paths.from_env()
    result = loader.load(paths, config(tmp_path / "trees"), safe=True, safe_reason="ORBERAD_SAFE=1")
    assert result.contributors == []
    assert states(result.found) == {"one": ("safe", "safe mode: plugins are not loaded")}
    assert (result.safe, result.safe_reason) == (True, "ORBERAD_SAFE=1")
    assert loader.last() is result
    assert not proof.exists()


def test_pyenv_decides_and_is_activated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = types.ModuleType("orberad.plugins.pyenv")
    activated: list[dict] = []
    fake.check = lambda paths, lock, m: (
        ("needs-sync", "run orberad plugin sync") if m.id == "two" else ("ok", "")
    )
    fake.activate = activated.append
    package = importlib.import_module("orberad.plugins")
    monkeypatch.setattr(package, "pyenv", fake, raising=False)
    monkeypatch.setitem(sys.modules, "orberad.plugins.pyenv", fake)
    make_tree(tmp_path, "one", python=["httpx"])
    make_tree(tmp_path, "two", python=["httpx"])
    make_tree(tmp_path, "three", requires={"two": ""})
    result = loader.load(Paths.from_env(), config(tmp_path))
    assert states(result.found)["two"] == ("needs-sync", "run orberad plugin sync")
    assert states(result.found)["three"] == ("blocked", "requires two, which is not loaded")
    assert [c.id for c in result.contributors] == ["one"]
    assert len(activated) == 1


@pytest.mark.parametrize("archive", [None, "/x/node.pyz"])
def test_a_light_load_prefers_the_node_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, archive: str | None
) -> None:
    monkeypatch.setattr(selfcmd, "_archive", lambda: archive)
    make_tree(tmp_path, "plain")
    tree = make_tree(tmp_path, "noded", node="yes")
    manifest = tree / "plugin.toml"
    manifest.write_text(
        manifest.read_text().replace('node = "orberad_noded:', 'node = "orberad_noded.node:')
    )
    (tree / "src" / "orberad_noded" / "node.py").write_text(
        plugin_code("noded").replace('"noded")', '"node")')
    )
    _, report = start(config(tmp_path), light=True)
    assert sys.orberad_test_log == (["node", "plain"] if archive is None else ["node"])
    assert set(report) == ({"noded", "plain"} if archive is None else {"noded"})
