"""`actl plugin check`: what an author should fix before publishing, and whether an installed
plugin still is what was installed. Ends with a trial boot, which runs the plugin's code."""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import ActlError, NotFound
from agentctl_core.kernel.paths import Paths, expand_user
from agentctl_core.plugins import trial

MAX_FILE = 10 * 1024 * 1024
MAX_TOTAL = 50 * 1024 * 1024
MAX_FILES = 5000
MAX_DEPTH = 20
LICENCE_FILES = ("LICENSE", "LICENSE.md", "COPYING")
WANTED = ("README.md", "tests", "pyproject.toml")
# What lies in an author's working directory without being part of the repository.
_IGNORED = {"__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "venv", "node_modules"}
_NOT_LOADED = "a required plugin or package may be missing, or it is disabled in config"


class _Problems(list):
    def __init__(self, prefix: str = "") -> None:
        super().__init__()
        self.prefix = prefix

    def error(self, text: str) -> None:
        self.append({"level": "error", "text": self.prefix + text})

    def warning(self, text: str) -> None:
        self.append({"level": "warning", "text": self.prefix + text})


def check(paths: Paths, config: Config, target: str | None) -> dict[str, Any]:
    """{"ok", "problems": [{"level", "text"}], "boot": [BootEntry]} of an id, a directory, or
    with None of every installed plugin."""
    if target is None:
        problems, boot = _installed(paths, config)
    elif _is_path(target):
        problems, boot = _directory(paths, Path(expand_user(target)).absolute())
    else:
        problems, boot = _one(paths, config, target)
    ok = not any(p["level"] == "error" for p in problems)
    return {"ok": ok, "problems": list(problems), "boot": boot}


def _is_path(target: str) -> bool:
    if target.startswith(("/", ".", "~")) or "/" in target:
        return True
    return Path(target).is_dir()


def _directory(paths: Paths, root: Path) -> tuple[_Problems, list[dict]]:
    problems = _Problems()
    if not root.is_dir():
        problems.error(f"{root} is not a directory")
        return problems, []
    manifest = _tree(root, problems)
    if manifest is None or not _has_entry(root, manifest, problems):
        return problems, []
    from agentctl_core.plugins import lock

    # An installed copy of the same id would make the two conflict.
    def without(data: dict) -> dict:
        data["plugins"].pop(manifest.id, None)
        return data

    installed = lock.entry(paths, manifest.id) is not None
    result = _trial(paths, without if installed else None, path=root)
    return problems, _judge(manifest.id, result, problems)


def _one(paths: Paths, config: Config, plugin_id: str) -> tuple[_Problems, list[dict]]:
    from agentctl_core.plugins import loader, lock

    found = [f for f in loader.discover(paths, config) if f.id == plugin_id]
    if not found:
        raise NotFound(f"no plugin {plugin_id} is installed")
    problems = _Problems()
    if not _installation(paths, found[0], problems):
        return problems, []
    enabled = lock.enabling([plugin_id], True) if found[0].state == "disabled" else None
    result = _trial(paths, enabled)
    return problems, _judge(plugin_id, result, problems)


def _installed(paths: Paths, config: Config) -> tuple[_Problems, list[dict]]:
    """Every installed plugin, with one trial boot for all of them."""
    from agentctl_core.plugins import loader

    problems = _Problems()
    loadable = []
    for found in loader.discover(paths, config):
        own = _Problems(f"{found.id}: ")
        if _installation(paths, found, own) and found.state == "load":
            loadable.append(found.id)
        problems += own
    if not loadable:
        return problems, []
    result = _trial(paths, None)
    boot = []
    for plugin_id in loadable:
        own = _Problems(f"{plugin_id}: ")
        boot += _judge(plugin_id, result, own)
        problems += own
    return problems, boot


def _installation(paths: Paths, found: Any, problems: _Problems) -> bool:
    """Check an installed tree; False when there is no point in booting it."""
    from agentctl_core.plugins import lock

    if found.state not in ("load", "disabled"):
        problems.error(f"{found.state}: {found.reason}")
        if not found.root.is_dir():
            return False
    manifest = _tree(found.root, problems)
    entry = lock.entry(paths, found.id) or {}
    if entry.get("tree") and lock.tree_digest(found.root) != entry["tree"]:
        problems.error("the files differ from what was installed")
        return False
    if manifest is None or found.state not in ("load", "disabled"):
        return False
    return _has_entry(found.root, manifest, problems)


def _tree(root: Path, problems: _Problems) -> Any | None:
    """Manifest, layout and files; the manifest, or None when it cannot be read."""
    from agentctl_core.plugins import manifest as manifests

    manifest = None
    if not (root / "plugin.toml").is_file():
        problems.error("plugin.toml is missing")
    else:
        try:
            manifest = manifests.read(root)
        except (ActlError, OSError) as error:
            problems.error(str(error))
    if not any((root / name).is_file() for name in LICENCE_FILES):
        problems.error("a licence file is missing (LICENSE, LICENSE.md or COPYING)")
    for name in WANTED:
        if not (root / name).exists():
            problems.warning(f"{name} is missing")
    package = None
    if manifest is not None:
        for text in manifest.warnings:
            problems.warning(text)
        package = f"src/{manifests.package_name(manifest.id)}"
        if not (root / package / "__init__.py").is_file():
            problems.error(f"{package}/__init__.py is missing")
    _files(root, package, problems)
    return manifest


def _walk(root: Path) -> Iterator[tuple[str, Path]]:
    """(path relative to root, path) of every directory and file; links are not followed."""
    for directory, folders, files in os.walk(root):
        top = Path(directory) == root
        folders[:] = sorted(f for f in folders if f not in _IGNORED and not (top and f == ".git"))
        for name in (*folders, *sorted(files)):
            if not (top and name == ".git"):
                path = Path(directory) / name
                yield path.relative_to(root).as_posix(), path


def _files(root: Path, package: str | None, problems: _Problems) -> None:
    """What an installation from git would refuse."""
    seen: dict[str, str] = {}
    count = total = 0
    for relative, path in _walk(root):
        shown = relative.encode("utf-8", "replace").decode()
        reason = _bad_name(relative)
        if reason:
            problems.error(f"{shown!r}: {reason}")
        folded = unicodedata.normalize("NFC", relative).casefold()
        if folded in seen:
            problems.error(f"{seen[folded]!r} and {shown!r} differ only in case or form")
        seen[folded] = shown
        if path.is_symlink():
            problems.error(f"{shown}: symbolic links are not accepted")
        elif path.is_dir():
            if path.name == "static" and package and not relative.startswith(f"{package}/"):
                problems.warning(f"{shown}: static files are only served from {package}/")
        elif not path.is_file():
            problems.error(f"{shown}: not a regular file")
        else:
            size = path.stat().st_size
            count, total = count + 1, total + size
            if size > MAX_FILE:
                problems.error(f"{shown}: larger than 10 MB")
    if count > MAX_FILES:
        problems.error(f"more than {MAX_FILES} files")
    if total > MAX_TOTAL:
        problems.error("the files are larger than 50 MB together")


def _bad_name(relative: str) -> str:
    """Why this path cannot be installed, judged by its last part; "" when it can."""
    parts = relative.split("/")
    name = parts[-1]
    try:
        length = len(name.encode("utf-8"))
    except UnicodeEncodeError:
        return "the name is not UTF-8"
    if name.lower() == ".git" or name.startswith("-"):
        return "this name is not accepted"
    if "\\" in name or ":" in name or any(unicodedata.category(c) == "Cc" for c in name):
        return "the name has a character that is not accepted"
    if length > 255:
        return "the name is longer than 255 bytes"
    return "nested too deeply" if len(parts) > MAX_DEPTH else ""


def _has_entry(root: Path, manifest: Any, problems: _Problems) -> bool:
    """Whether the tree can be booted: its entry modules exist and nothing lies beside them."""
    from agentctl_core.plugins import loader
    from agentctl_core.plugins import manifest as manifests

    found = True
    for name in loader.strangers(root, manifests.package_name(manifest.id)):
        problems.error(f"src/{name}: src/ holds only the plugin's package")
        found = False
    for entry in filter(None, (manifest.entry, manifest.node_entry)):
        module = entry.partition(":")[0]
        base = root.joinpath("src", *module.split("."))
        if not (base / "__init__.py").is_file() and not Path(f"{base}.py").is_file():
            problems.error(f"the entry module {module} has no file under src/")
            found = False
    return found


def _trial(
    paths: Paths, change: Callable[[dict], dict] | None, *, path: Path | None = None
) -> dict[str, Any]:
    """A trial boot, on a changed copy of the lock when `change` is given."""
    if change is None:
        return trial.run(paths, path=path)
    candidate = trial.candidate(paths, change)
    try:
        return trial.run(paths, path=path, lock=candidate)
    finally:
        candidate.unlink(missing_ok=True)


def _judge(plugin_id: str, result: dict[str, Any], problems: _Problems) -> list[dict]:
    """The boot entries of one plugin; other plugins' failures are not its problem."""
    entries = [*result["report"], *result["light"]]
    own = [e for n, e in enumerate(entries) if e["owner"] == plugin_id and e not in entries[:n]]
    for entry in own:
        if entry["status"] != "ok":
            problems.error(f"the trial boot: {entry['status']}: {entry['reason']}")
    if not own:
        if not result["ok"]:
            problems.error(f"the trial boot failed: {result['reason']}")
        else:
            problems.error(f"the trial boot did not load it: {_NOT_LOADED}")
    return own
