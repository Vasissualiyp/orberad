"""Import rules of docs/interfaces.md section 2, checked statically on every module."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parent.parent / "src" / "orberad"
ORDER = ["kernel", "model", "tmux", "harness", "agents", "hosts", "groups", "timeline"]
SURFACES = {"web", "tui", "cli", "mcp"}
EVERYTHING = set(ORDER) | SURFACES | {"workspaces", "notify", "auth", "plugins", "testing", "hook"}
EVERYTHING |= {"builtin", "entry"}
ALLOWED: dict[str, set[str]] = {name: set(ORDER[:i]) for i, name in enumerate(ORDER)}
ALLOWED |= {
    "workspaces": {"kernel", "model", "hosts"},
    "notify": {"kernel", "model"},
    "auth": {"kernel", "model"},
    "plugins": {"kernel"},
    "mcp": set(ORDER) | {"workspaces", "auth"},
    "web": EVERYTHING - {"tui", "cli", "mcp", "testing", "builtin", "entry", "hook"},
    "tui": EVERYTHING - {"web", "cli", "mcp", "plugins", "testing", "builtin", "entry", "hook"},
    "cli": EVERYTHING - {"web", "tui", "mcp", "testing", "builtin", "entry", "hook"},
    "testing": EVERYTHING,
    "builtin": EVERYTHING,
    "hook": {"kernel", "model", "harness"},
    "entry": EVERYTHING,
    "__main__": {"entry"},
}
# The server boots the contributors itself: the one module of a surface that may see the list.
# `plugin push` sends a plugin to another machine: reaching one is the one thing plugins/ borrows.
COMPOSES = {("orberad.web.serve", "builtin"), ("orberad.plugins.push", "hosts")}
THIRD_PARTY = {
    "web": {"starlette", "uvicorn", "segno"},
    "auth": {"cryptography", "fido2"},
    "notify": {"cryptography"},  # only lazily
    "cli": {"segno"},
    "tui": {"textual"},
    "testing": {"pytest", "playwright"},
}
# What one module may import and the rest of its area may not.
MODULE_THIRD_PARTY = {"orberad.plugins.pydeps": {"packaging"}}
# Inside web, only the adapter and the listeners know Starlette and uvicorn.
ADAPTERS = {"orberad.web.app", "orberad.web.listeners"}
HOOK_HARNESS = {
    "orberad.harness",
    "orberad.harness.base",
    "orberad.harness.registry",
}


def module_name(path: Path) -> str:
    parts = list(path.relative_to(PKG.parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def is_module(name: str) -> bool:
    parts = name.split(".")
    if parts[0] != "orberad" or len(parts) < 2:
        return False
    target = PKG.joinpath(*parts[1:])
    return target.with_suffix(".py").is_file() or (target / "__init__.py").is_file()


def imports(path: Path) -> list[tuple[str, int]]:
    """Absolute names of everything a module imports, with line numbers."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    me = module_name(path)
    package = me if path.name == "__init__.py" else me.rpartition(".")[0]
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - (node.level - 1)]
                name = ".".join(base + ([node.module] if node.module else []))
            else:
                name = node.module or ""
            out.append((name, node.lineno))
            # `from package import submodule` imports the submodule, so it is checked as one.
            out += [
                (f"{name}.{alias.name}", node.lineno)
                for alias in node.names
                if is_module(f"{name}.{alias.name}")
            ]
    return out


def area(name: str) -> str | None:
    parts = name.split(".")
    return parts[1] if parts[0] == "orberad" and len(parts) > 1 else None


def violations() -> list[str]:
    found = []
    for path in sorted(PKG.rglob("*.py")):
        me = module_name(path)
        mine = area(me)
        if mine is None:
            continue
        for name, line in imports(path):
            top = name.split(".")[0]
            where = f"{path.relative_to(PKG.parent)}:{line}: {me} imports {name}"
            if top == "orberad":
                other = area(name)
                if other is None or other == mine:
                    rails = me == "orberad.agents.rails" and other == "agents"
                    if rails and name not in {
                        "orberad.agents",
                        "orberad.agents.records",
                    }:
                        found.append(where + " (agents.rails may use only agents.records)")
                    continue
                if other not in ALLOWED.get(mine, set()) and (me, other) not in COMPOSES:
                    found.append(where)
                elif mine == "hook" and other == "harness" and name not in HOOK_HARNESS:
                    found.append(
                        where + " (the hook entry loads harnesses through harness.registry)"
                    )
            elif top not in sys.stdlib_module_names and top not in (
                THIRD_PARTY.get(mine, set()) | MODULE_THIRD_PARTY.get(me, set())
            ):
                found.append(where + " (third-party import not allowed here)")
            elif top in {"starlette", "uvicorn"} and me not in ADAPTERS:
                found.append(where + " (only web.app and web.listeners may import it)")
    return found


def test_import_rules() -> None:
    assert violations() == []


def test_rule_table_is_complete() -> None:
    for path in PKG.iterdir():
        name = path.stem if path.suffix == ".py" else path.name
        if path.name.startswith(("_", ".")) or not (path.is_dir() or path.suffix == ".py"):
            continue
        assert name in ALLOWED, f"{name} is not in the import rule table of tests/test_imports.py"


@pytest.mark.parametrize(
    ("module", "source", "refused"),
    [
        ("kernel/x.py", "from orberad import model", True),
        ("kernel/x.py", "from .. import model", True),
        ("kernel/x.py", "import orberad.model", True),
        ("kernel/x.py", "from orberad import __version__", False),
        ("kernel/x.py", "import yaml", True),
        ("model/x.py", "from orberad import kernel", False),
        ("agents/rails.py", "from orberad.agents import records", False),
        ("agents/rails.py", "from orberad.agents import send", True),
        ("hook.py", "from orberad.harness import registry", False),
        ("hook.py", "from orberad.harness import claude", True),
        ("web/app.py", "import starlette", False),
        ("web/listeners.py", "import uvicorn", False),
        ("web/routes/x.py", "import starlette", True),
        ("web/http.py", "from uvicorn import Server", True),
        ("web/cmd.py", "import segno", False),
        ("web/serve.py", "from orberad import builtin", False),
        ("web/app.py", "from orberad import builtin", True),
        ("web/serve.py", "from orberad import entry", True),
        ("cli/x.py", "from orberad import builtin", True),
        ("entry.py", "from orberad import builtin, web, cli", False),
        ("__main__.py", "from orberad.entry import main", False),
        ("__main__.py", "from orberad import cli", True),
        ("plugins/x.py", "from orberad import kernel", False),
        ("plugins/x.py", "from orberad import builtin", True),
        ("plugins/x.py", "import packaging", True),
        ("plugins/pydeps.py", "import packaging", False),
        ("plugins/push.py", "from orberad import hosts", False),
        ("plugins/x.py", "from orberad import hosts", True),
        ("cli/x.py", "from orberad import plugins", False),
        ("kernel/x.py", "from orberad import plugins", True),
    ],
)
def test_the_checker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, module: str, source: str, refused: bool
) -> None:
    package = tmp_path / "orberad"
    modules = [
        "kernel",
        "model",
        "agents",
        "harness",
        "harness/claude",
        "web",
        "web/routes",
        "cli",
        "hosts",
        "plugins",
    ]
    for name in modules:
        (package / name).mkdir(parents=True, exist_ok=True)
        (package / name / "__init__.py").write_text("")
    for name in [
        "agents/records.py",
        "agents/send.py",
        "harness/registry.py",
        "builtin.py",
        "entry.py",
    ]:
        (package / name).write_text("")
    (package / module).write_text(source + "\n")
    monkeypatch.setitem(globals(), "PKG", package)
    assert bool(violations()) is refused


@pytest.mark.parametrize("path", sorted((PKG / "hosts").glob("*.py")), ids=lambda path: path.stem)
def test_a_module_of_hosts_can_be_imported_first(path: Path) -> None:
    """These modules need each other: an import that only works in one order shows here."""
    code = f"import sys; sys.path.insert(0, {str(PKG.parent)!r}); import {module_name(path)}"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
