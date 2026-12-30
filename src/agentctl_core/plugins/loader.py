"""Find the installed plugins, check their prerequisites and hand boot one guarded contributor
for each that may load.

Nothing of a plugin is imported before boot calls its guard's register().
"""

from __future__ import annotations

import importlib
import os
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentctl_core import INTERFACE_VERSION
from agentctl_core.kernel import plugincode, selfcmd
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import ActlError, NoHome
from agentctl_core.kernel.paths import Paths, expand_user
from agentctl_core.kernel.store import JsonStore

if TYPE_CHECKING:
    from agentctl_core.plugins.manifest import Manifest

WARN_S = 10.0


@dataclass(frozen=True)
class Found:
    id: str
    root: Path  # the tree loaded
    source: dict  # {"kind": "git"|"linked"|"config", ...}
    manifest: Manifest | None  # None when unreadable
    enabled: bool
    commit: str | None
    state: str  # "load", or the state word of what is not loaded (interfaces 19.4)
    reason: str = ""


@dataclass
class LoadResult:
    found: list[Found]
    contributors: list[Any]  # what builtin feeds to boot
    safe: bool
    safe_reason: str


_last: list[LoadResult] = []  # the latest only
# Set by the trial boot: called with the id before a plugin's code runs, and with "" after.
progress: Callable[[str], None] | None = None


def _note(plugin_id: str) -> None:
    if progress is not None:
        progress(plugin_id)


def last() -> LoadResult | None:
    """The result of the last load() in this process."""
    return _last[0] if _last else None


def discover(paths: Paths, config: Config, *, lock_path: Path | None = None) -> list[Found]:
    """Every installed plugin with what would happen to it; imports no plugin code."""
    lock = _read_lock(paths, lock_path)
    found = [_locked(paths, i, e) for i, e in sorted(lock.get("plugins", {}).items())]
    found += _configured(config, lock.get("overrides", {}))
    found = _conflicts(found)
    off = config.get("plugins.disabled", [])
    found = [_switched_off(f, off) for f in found]
    return _prerequisites(paths, lock, found)


def load(
    paths: Paths,
    config: Config,
    *,
    light: bool = False,
    lock_path: Path | None = None,
    safe: bool = False,
    safe_reason: str = "",
) -> LoadResult:
    found = discover(paths, config, lock_path=lock_path)
    plugincode.note_installed(f.id for f in found)
    contributors: list[Any] = []
    if safe:
        why = "safe mode: plugins are not loaded"
        found = [_state(f, "safe", why) if f.state == "load" else f for f in found]
    else:
        warn_s = config.get("plugins.import_warn_s", WARN_S)
        ready = [f for f in found if f.state == "load"]
        for plugin in ready:
            source = str(plugin.root / "src")
            if source not in sys.path:
                sys.path.append(source)  # last: a plugin never shadows the program
        if ready:
            from agentctl_core.plugins import pyenv

            pyenv.activate(_read_lock(paths, lock_path))
        for plugin in ready:
            # A node archive has only the standard library: the main entry may not import there.
            if light and not plugin.manifest.node_entry and selfcmd._archive():
                why = "no [entry] node: not loaded on a node archive"
                found[found.index(plugin)] = _state(plugin, "skipped", why)
                continue
            contributors.append(_Guarded(plugin, light, warn_s))
    result = LoadResult(found, contributors, safe, safe_reason)
    _last[:] = [result]
    return result


def _read_lock(paths: Paths, lock_path: Path | None) -> dict:
    if lock_path is not None:
        return JsonStore(lock_path).read()
    from agentctl_core.plugins import lock

    return lock.read(paths)


def _state(found: Found, state: str, reason: str) -> Found:
    return Found(**{**vars(found), "state": state, "reason": reason})


def _tree(
    plugin_id: str,
    root: Path,
    source: dict,
    *,
    enabled: bool,
    commit: str | None = None,
    installed_as: str = "",
) -> Found:
    """A Found with the manifest of `root` read, or `failed` with why it cannot be."""
    from agentctl_core.plugins import manifest

    try:
        read = manifest.read(root)
    except (ActlError, OSError, ValueError) as error:
        return Found(plugin_id, root, source, None, enabled, commit, "failed", str(error))
    if installed_as and read.id != installed_as:
        why = f"plugin.toml says id {read.id}, installed as {installed_as}"
        return Found(installed_as, root, source, None, enabled, commit, "failed", why)
    others = strangers(root, manifest.package_name(read.id))
    if others:
        why = f"src/ may hold only {manifest.package_name(read.id)}, not {', '.join(others)}"
        return Found(read.id, root, source, read, enabled, commit, "failed", why)
    return Found(read.id, root, source, read, enabled, commit, "load")


def strangers(root: Path, package: str) -> list[str]:
    """What `src/` holds besides the plugin's package: it would be importable by everyone."""
    try:
        names = os.listdir(root / "src")
    except OSError:
        return []
    ignored = (package, "__pycache__")
    return sorted(
        n
        for n in names
        if n not in ignored and not n.startswith(".") and not n.endswith(".egg-info")
    )


def _locked(paths: Paths, plugin_id: str, entry: dict) -> Found:
    source = dict(entry.get("source", {}))
    enabled = bool(entry.get("enabled"))
    if source.get("kind") == "linked":
        root = Path(source.get("path", ""))
        return _tree(plugin_id, root, source, enabled=enabled, installed_as=plugin_id)
    from agentctl_core.plugins import lock

    commit = str(entry.get("commit") or "")
    root = lock.tree_dir(paths, plugin_id, commit)
    try:
        marker = (root / ".actl-tree").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        marker = None
    if marker is None or marker != entry.get("tree"):
        why = f"files of {commit[:12]} are missing; run actl plugin update {plugin_id}"
        return Found(plugin_id, root, source, None, enabled, commit, "blocked", why)
    return _tree(plugin_id, root, source, enabled=enabled, commit=commit, installed_as=plugin_id)


def _configured(config: Config, overrides: dict) -> list[Found]:
    """The trees named by `[plugins] paths`: a tree itself, or a directory of trees."""
    out: list[Found] = []
    seen: set[Path] = set()
    for text in config.get("plugins.paths", []):
        path = Path(expand_user(text))
        try:
            if not path.is_absolute() or not path.is_dir():
                raise OSError("not an existing directory given as an absolute path")
            children = [path] if (path / "plugin.toml").is_file() else sorted(path.iterdir())
        except (OSError, NoHome) as error:
            source = {"kind": "config", "path": str(path)}
            why = f"{path}: {error}"
            out.append(Found(str(path), path, source, None, True, None, "blocked", why))
            continue
        for root in children:
            if not (root / "plugin.toml").is_file() or root.resolve() in seen:
                continue
            seen.add(root.resolve())
            plugin = _tree(root.name, root, {"kind": "config", "path": str(root)}, enabled=True)
            enabled = overrides.get(plugin.id, {}).get("enabled") is not False
            out.append(Found(**{**vars(plugin), "enabled": enabled}))
    return out


def _conflicts(found: list[Found]) -> list[Found]:
    sources: dict[str, list[str]] = {}
    for plugin in found:
        text = plugin.source.get("url") or plugin.source.get("path") or str(plugin.root)
        sources.setdefault(plugin.id, []).append(text)
    out = []
    for plugin in found:
        where = sources[plugin.id]
        why = f"{plugin.id} is installed twice: {' and '.join(where)}; remove one"
        out.append(_state(plugin, "conflict", why) if len(where) > 1 else plugin)
    return out


def _switched_off(found: Found, off: list[str]) -> Found:
    if found.state != "load":
        return found
    if not found.enabled:
        return _state(found, "disabled", "disabled")
    if found.id in off:
        return _state(found, "disabled", "disabled in config")
    return found


def _prerequisites(paths: Paths, lock: dict, found: list[Found]) -> list[Found]:
    """Block what cannot load, until no block takes another plugin with it."""
    changed = True
    while changed:
        changed = False
        by_id = {f.id: f for f in found}
        for index, plugin in enumerate(found):
            if plugin.state != "load":
                continue
            unmet = _unmet(paths, lock, plugin.manifest, by_id)
            if unmet:
                found[index] = by_id[plugin.id] = _state(plugin, *unmet)
                changed = True
    return found


def _unmet(
    paths: Paths, lock: dict, wanted: Manifest, by_id: dict[str, Found]
) -> tuple[str, str] | None:
    """(state, reason) of the first prerequisite of `wanted` that is not met."""
    from agentctl_core.plugins import manifest

    if not manifest.fits(INTERFACE_VERSION, wanted.core):
        return "blocked", f"needs core {wanted.core}, this is {INTERFACE_VERSION}"
    for other, spec in wanted.requires.items():
        needs = f"requires {other} {spec}".rstrip() + ", which"
        dep = by_id.get(other)
        if dep is None:
            return "blocked", f"{needs} is not installed"
        if dep.state == "disabled":
            return "blocked", f"{needs} is disabled"
        if dep.manifest and not manifest.fits(dep.manifest.version, spec):
            return "blocked", f"{needs} has {dep.manifest.version}"
        if dep.state != "load":
            return "blocked", f"{needs} is not loaded"
    if not wanted.python:
        return None
    from agentctl_core.plugins import pyenv

    state, reason = pyenv.check(paths, lock, wanted)
    return None if state == "ok" else (state, reason)


class _Guarded:
    """The contributor fed to boot for one plugin: whatever the plugin raises fails it alone."""

    def __init__(self, found: Found, light: bool, warn_s: float) -> None:
        assert found.manifest is not None
        self.id = self.owner = found.id
        self.requires = tuple(found.manifest.requires)
        self.optional = tuple(found.manifest.optional)
        self._found, self._light, self._warn_s = found, light, warn_s

    def register(self, api: Any) -> None:
        timer = threading.Timer(self._warn_s, self._still_loading)
        timer.daemon = True
        timer.start()
        _note(self.id)
        try:
            self._register(api)
        except BaseException as error:
            raise RuntimeError(_text(error)) from error
        finally:
            timer.cancel()
            _note("")
        api.ready[:] = [_shield(callback, self.id) for callback in api.ready]
        for op, _args, kwargs in api.calls:
            if op == "define" and kwargs["validate"]:  # runs when others contribute
                kwargs["validate"] = _shield(kwargs["validate"], self.id)

    def _still_loading(self) -> None:
        print(
            f"actl: plugin {self.id} is still loading after {self._warn_s:g} s; to start "
            f"without it: actl plugin disable {self.id}, or ACTL_SAFE=1",
            file=sys.stderr,
            flush=True,
        )

    def _register(self, api: Any) -> None:
        from agentctl_core.plugins import manifest

        declared = self._found.manifest
        entry = (self._light and declared.node_entry) or declared.entry
        module_name, _, attribute = entry.partition(":")
        package = manifest.package_name(self.id)
        home = (self._found.root / "src" / package).resolve()
        _import_from(package, home)
        value = _import_from(module_name, home)
        for part in attribute.split("."):
            value = getattr(value, part)
        if isinstance(value, type) or (callable(value) and not hasattr(value, "register")):
            value = value()
        for inner in value if isinstance(value, (list, tuple)) else [value]:
            if not callable(getattr(inner, "register", None)):
                raise TypeError("not a contributor: it needs id, owner and register")
            if getattr(inner, "owner", None) != self.id:
                raise ValueError(f"owner must be {self.id}")
            inner.register(api)


def _import_from(name: str, home: Path) -> Any:
    """Import `name` and check that it is the plugin's own file, not a namesake elsewhere."""
    module = importlib.import_module(name)
    file = getattr(module, "__file__", None) or next(iter(getattr(module, "__path__", ())), "")
    if not file or not Path(file).resolve().is_relative_to(home):
        raise ImportError(f"{name} is imported from {file or '?'}, not from the plugin's tree")
    return module


def _text(error: BaseException) -> str:
    try:
        return _describe(error)
    except BaseException:  # the plugin's own __str__
        return type(error).__name__


def _describe(error: BaseException) -> str:
    if isinstance(error, KeyboardInterrupt):
        return "interrupted while loading"
    if isinstance(error, Exception):
        return str(error) or type(error).__name__
    return f"{type(error).__name__}: {error}".removesuffix(": ")


def _shield(callback: Callable[..., None], plugin_id: str) -> Callable[..., None]:
    """A plugin's callback, with what boot would not catch turned into what it does."""

    def run(*args: Any) -> None:
        _note(plugin_id)
        try:
            callback(*args)
        except BaseException as error:
            raise RuntimeError(_text(error)) from error
        finally:
            _note("")

    return run
