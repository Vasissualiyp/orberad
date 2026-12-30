"""Helpers for the tests of a plugin: make a tree, boot with it, serve it.

Use them with the isolation plugin, `pytest_plugins = ["agentctl_core.testing.isolation"]`. A
`tree` is the directory that holds a plugin's `plugin.toml`.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentctl_core import builtin
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.contrib import BootEntry
from agentctl_core.kernel.errors import NotFound
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import require_home
from agentctl_core.testing.web import ServerProcess, pair

Trees = Path | Sequence[Path]


def home_with(tree: Trees, home: Path | None = None, *, linked: bool = False) -> Path:
    """An ACTL_HOME (a fresh one unless `home` is given) that has the trees: named in
    `[plugins] paths`, or with `linked` as linked entries of the lock."""
    trees = _trees(tree)
    home = Path(home).absolute() if home else _fresh_home()
    require_home({"ACTL_HOME": str(home)})
    paths = Paths.from_env({"ACTL_HOME": str(home)})
    if linked:
        _link(paths, trees)
    else:
        paths.config_d.mkdir(parents=True, exist_ok=True)
        text = f"[plugins]\npaths = {_toml([str(t) for t in trees])}\n"
        (paths.config_d / "10-plugins.toml").write_text(text, encoding="utf-8")
    return home


def boot_with(tree: Trees, *, home: Path | None = None, backend: str = "fixture") -> Booted:
    """Boot the base with the trees as a command would. ACTL_HOME is as it was afterwards: code
    that reads it when called, not at boot, sees the caller's; `booted.paths` is the home used."""
    trees = _trees(tree)
    home = home_with(trees, home)
    _forget(trees)
    with _environment(home):
        paths = Paths.from_env()
        settings = config.load(paths)
        found = builtin.contributors(config=settings, env=dict(os.environ), backend=backend)
        return boot(
            found,
            paths=paths,
            config=settings,
            surface="cli",
            disabled=builtin.disabled_owners(settings),
        )


def report_of(booted: Booted, plugin_id: str) -> BootEntry:
    """The plugin's line of the boot report, a failed or skipped one first; NotFound without."""
    found = [e for e in booted.report if e.owner == plugin_id]
    if not found:
        raise NotFound(f"{plugin_id} is not in the boot report")
    return next((e for e in found if e.status != "ok"), found[0])


def contract(tree: Path, beside: Trees = ()) -> list[str]:
    """What is wrong with a plugin, for one line of its tests: `assert contract(tree) == []`.
    `beside` are the trees it requires (or may use), booted with it."""
    from agentctl_core.plugins import lint

    tree = Path(tree).absolute()
    # A home without the tree: the trial boot of the check adds it itself.
    home = home_with(beside) if beside else _fresh_home()
    with _environment(home):
        paths = Paths.from_env()
        result = lint.check(paths, config.load(paths), str(tree))
    problems = [p["text"] for p in result["problems"] if p["level"] == "error"]
    try:
        plugin_id = tomllib.loads((tree / "plugin.toml").read_text(encoding="utf-8"))["id"]
    except (OSError, ValueError, KeyError):
        return problems or [f"{tree}: plugin.toml has no readable id"]
    booted = boot_with([*_trees(beside), tree])
    problems += [f"{e.id} {e.status}: {e.reason}" for e in booted.report if e.status != "ok"]
    if not any(e.owner == plugin_id for e in booted.report):
        problems.append(f"{plugin_id} was not loaded")
    return problems


@contextlib.contextmanager
def fixture_server(tree: Trees, *, home: Path | None = None) -> Iterator[ServerProcess]:
    """A real `actl web serve --fixture` with the trees; `server.session` is paired as owner.

    That uses up `server.pair_link`: a code works once. For a browser, ask the session for another
    link: `server.session.post("/api/pair", {"via": "click"}).json()["link"]`."""
    home = home_with(tree, home)
    with ServerProcess("--fixture", env={"ACTL_HOME": str(home)}) as server:
        server.session = pair(server.url, server.pair_link)  # type: ignore[attr-defined]
        yield server


def make_tree(
    root: Path,
    plugin_id: str,
    *,
    body: str = "",
    requires: Mapping[str, str] | None = None,
    python: Sequence[str] | None = None,
    commands: Sequence[str | Mapping[str, Any]] | None = None,
    version: str = "0.1.0",
    node: str = "",
) -> Path:
    """Write a minimal valid plugin into `root` and return it.

    `body` is the source of the package's plugin.py and must define `Plugin`, a contributor class;
    empty, it is one that adds nothing. `node` is the source of node.py, which must define
    `contributor`. `requires` may replace the range of "core" too.
    """
    root = Path(root).absolute()
    package = "actl_" + plugin_id.replace("-", "_")
    source = root / "src" / package
    source.mkdir(parents=True, exist_ok=True)
    body = body or (
        "class Plugin:\n"
        f"    id = owner = {plugin_id!r}\n\n"
        "    def register(self, api):\n"
        "        pass\n"
    )
    files = {
        "plugin.py": body,
        "__init__.py": (
            f"from {package}.plugin import Plugin\n\n\ndef contributor():\n    return Plugin()\n"
        ),
    }
    if node:
        files["node.py"] = node
    for name, text in files.items():
        (source / name).write_text(text, encoding="utf-8")
    tables: dict[str, dict[str, Any]] = {
        "requires": {"core": ">=1,<2", **(requires or {})},
        "python": {"dependencies": list(python or ())},
        "system": {"commands": list(commands or ())},
        "entry": {"python": f"{package}:contributor"},
    }
    if node:
        tables["entry"]["node"] = f"{package}.node:contributor"
    head = {
        "manifest": 1,
        "id": plugin_id,
        "name": plugin_id.replace("-", " ").title(),
        "version": version,
        "description": "A plugin made for a test.",
        "license": "AGPL-3.0-or-later",
    }
    lines = [f"{key} = {_toml(value)}" for key, value in head.items()]
    for table, values in tables.items():
        lines += ["", f"[{table}]"]
        lines += [f"{_toml(key)} = {_toml(value)}" for key, value in values.items()]
    (root / "plugin.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "LICENSE").write_text("A stand-in for the licence text.\n", encoding="utf-8")
    return root


def git_repo(tree: Path, bare: Path) -> str:
    """Commit the tree to the branch main of the bare repository `bare` and return the commit.
    The repository is made if it is not there; again on the same one adds a commit."""
    # Nothing of the person's git set-up (signing, hooks, identity) takes part.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args: str) -> str:
        command = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args]
        done = subprocess.run(
            command, cwd=tree, env=env, check=True, capture_output=True, text=True
        )
        return done.stdout.strip()

    bare = Path(bare).absolute()
    git("-c", "init.defaultBranch=main", "init", "--bare", "--template=", str(bare))
    work = (f"--git-dir={bare}", f"--work-tree={Path(tree).absolute()}")
    git(*work, "add", "-A", "--", ".", ":(exclude,glob)**/__pycache__/**")
    git(*work, "commit", "--allow-empty", "-m", "A version of the plugin")
    return git(*work, "rev-parse", "HEAD")


def _trees(tree: Trees) -> list[Path]:
    trees = [tree] if isinstance(tree, (str, Path)) else tree
    return [Path(t).absolute() for t in trees]


def _fresh_home() -> Path:
    return Path(tempfile.mkdtemp(prefix="actl-home-"))


def _link(paths: Paths, trees: list[Path]) -> None:
    from agentctl_core.plugins import lock, manifest

    for root in trees:
        found = manifest.read(root)
        entry = {
            "source": {"kind": "linked", "path": str(root)},
            "commit": None,
            "tree": None,
            "version": found.version,
            "enabled": True,
            "installed": iso(),
            "previous": [],
            "trial": None,
        }
        lock.put(paths, found.id, entry)


def _forget(trees: list[Path]) -> None:
    """Drop what an earlier boot of this process imported under the same package names from
    elsewhere: a second tree with the same id would otherwise get the first one's code."""
    sources = [t / "src" for t in trees]
    names = {p.name for s in sources for p in s.glob("actl_*") if p.is_dir()}
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        ours = name.partition(".")[0] in names and file
        if ours and not any(Path(file).is_relative_to(s) for s in sources):
            del sys.modules[name]
    sys.path[:] = [
        entry
        for entry in sys.path
        if Path(entry) in sources
        or Path(entry).name != "src"
        or not any((Path(entry) / name).is_dir() for name in names)
    ]


@contextlib.contextmanager
def _environment(home: Path) -> Iterator[None]:
    before = os.environ.get("ACTL_HOME")
    os.environ["ACTL_HOME"] = str(home)
    try:
        yield
    finally:
        if before is None:
            del os.environ["ACTL_HOME"]
        else:
            os.environ["ACTL_HOME"] = before


def _toml(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{_toml(k)} = {_toml(v)}" for k, v in value.items()) + "}"
    return "[" + ", ".join(map(_toml, value)) + "]"
