"""Changes to the set of installed plugins: link a directory, enable, disable, remove.

No plugin code is imported here. Every operation checks first and then writes the lock once, so
that a refusal changes nothing.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tomllib
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentctl_core import INTERFACE_VERSION
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.paths import Paths, expand_user
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import asking
from agentctl_core.plugins import notice as notices
from agentctl_core.plugins import trial as trials

# (candidate lock, the ids that the change concerns) -> {"ok", "reason", ...}
Trial = Callable[[Path, Collection[str]], dict]


def link(
    paths: Paths,
    config: Config,
    directory: Path,
    *,
    yes: bool,
    force: bool = False,
    trial: Trial | None = None,
    as_json: bool = False,
) -> dict:
    """Install a local directory in place, not pinned, after showing what it declares."""
    from agentctl_core.plugins import loader, lock, manifest

    root = Path(os.path.abspath(expand_user(directory)))
    if not root.is_dir():
        raise Refused("bad_request", f"{root} is not a directory")
    m = manifest.read(root)
    others = loader.strangers(root, manifest.package_name(m.id))
    if others:
        package = manifest.package_name(m.id)
        raise Refused("bad_request", f"src/ may hold only {package}, not {', '.join(others)}")
    found = _by_id(paths, config)
    _check_new(found, m.id)
    notice = _linked_notice(paths, config, m, root, found)
    if not asking.agree(notice, "Install this plugin?", yes=yes, as_json=as_json):
        raise Refused("confirm_required", "not installed")

    _requirements(paths, config, found, [m], cascade=False, asked=set())
    if not force:
        _check_commands([m])
    python = _python(paths, config, found, [m])
    entry = {
        "source": {"kind": "linked", "path": str(root)},
        "commit": None,
        "tree": None,
        "version": m.version,
        "enabled": True,
        "installed": iso(),
        "previous": [],
        "trial": None,
    }

    def add(data: dict) -> dict:
        if m.id in data["plugins"]:  # added while the question was open
            raise Refused("plugin_conflict", f"{m.id} is already installed")
        data["plugins"][m.id] = entry
        data["python"] = python
        return data

    if trials.checked(paths, found, [m.id], add, trial):
        entry["trial"] = {"ok": True, "at": iso(), "reason": ""}
    lock.update(paths, add)
    return {"added": m.id, "notice": notice, "restart": _running(paths)}


def enable(
    paths: Paths,
    config: Config,
    ids: Sequence[str],
    *,
    force: bool = False,
    cascade: bool = False,
    trial: Trial | None = None,
) -> dict:
    from agentctl_core.plugins import lock

    found = _by_id(paths, config)
    ids = list(dict.fromkeys(ids))
    start = [_usable(config, _installed(found, i)) for i in ids]
    needed = _requirements(paths, config, found, start, cascade=cascade, asked=set(ids))
    changed = [m.id for m in needed if not found[m.id].enabled]
    if not changed:
        return {"changed": [], "restart": False}
    adding = [found[i].manifest for i in changed]
    if not force:
        _check_commands(adding)
    python = _python(paths, config, found, adding)

    def switch_on(data: dict) -> dict:
        return {**lock.enabling(changed, True)(data), "python": python}

    trials.checked(paths, found, changed, switch_on, trial)
    lock.update(paths, switch_on)
    return {"changed": changed, "restart": _running(paths)}


def disable(paths: Paths, config: Config, ids: Sequence[str], *, cascade: bool = False) -> dict:
    from agentctl_core.plugins import lock

    found = _by_id(paths, config)
    ids = list(dict.fromkeys(ids))
    for ident in ids:
        _installed(found, ident)
    others = _dependants(found, ids, cascade=cascade)
    changed = [i for i in [*ids, *others] if found[i].enabled]
    if not changed:
        return {"changed": [], "restart": False}
    lock.set_enabled(paths, changed, False)
    return {"changed": changed, "restart": _running(paths)}


def remove(
    paths: Paths, config: Config, plugin_id: str, *, purge: bool = False, cascade: bool = False
) -> dict:
    from agentctl_core.plugins import lock, manifest

    manifest.check_id(plugin_id, reserved=False)  # it names directories below
    found = _by_id(paths, config)
    entry = lock.entry(paths, plugin_id)
    if entry is None:
        _installed(found, plugin_id)
        file = _config_file(config, "paths")
        raise Refused(
            "bad_request", f"{plugin_id} comes from [plugins] paths in {file}; remove it there"
        )
    others = _dependants(found, [plugin_id], cascade=cascade)
    linked = entry.get("source", {}).get("kind") == "linked"
    using = lock.in_use(paths).get(plugin_id, set())

    def change(data: dict) -> dict:
        data["plugins"].pop(plugin_id, None)
        data["overrides"].pop(plugin_id, None)
        return lock.enabling(others, False)(data)

    with JsonStore(paths.plugins_dir / "install").lock():  # not while an install writes there
        lock.update(paths, change)
        kept = [] if linked else _delete_trees(paths.plugins_dir / plugin_id, using)
    answer: dict[str, Any] = {
        "removed": plugin_id,
        "kept": kept,
        "purged": purge,
        "restart": _running(paths),
    }
    if purge:
        _purge(paths, plugin_id)
        if config.section(f"plugins.{plugin_id}"):
            answer["config"] = f"[plugins.{plugin_id}] in your config files stays; remove it there"
    return answer


def _linked_notice(
    paths: Paths, config: Config, m: Any, root: Path, found: Mapping[str, Any]
) -> dict:
    """The notice of a linked directory: what its manifest declares, before anything runs."""
    from agentctl_core.plugins import index

    digest = hashlib.sha256((root / "plugin.toml").read_bytes()).hexdigest()
    return notices.build(
        "add",
        m,
        source={"kind": "linked", "path": str(root)},
        info={"manifest_sha": digest},
        installed={i: f.manifest.version for i, f in found.items() if f.manifest},
        present=lambda name: shutil.which(name) is not None,
        known=lambda other: index.offered(paths, config, other) is not None,
    )


def _python(paths: Paths, config: Config, found: Mapping[str, Any], adding: Sequence[Any]) -> dict:
    """The lock's "python" value with `adding` among the enabled plugins; what they need and
    actl lacks is installed (plugins/pydeps.py). {} when none of them asks for a package."""
    enabled = {m.id: m for m in [*enabled_manifests(found.values()), *adding]}
    if not any(m.python for m in enabled.values()):
        return {}
    from agentctl_core.plugins import pydeps

    return pydeps.plan(paths, config, list(enabled.values()))


def enabled_manifests(found: Iterable[Any]) -> list[Any]:
    """Of the plugins that are switched on: disabled, broken and doubled ones stay out."""
    states = ("load", "blocked", "needs-sync")
    return [f.manifest for f in found if f.manifest and f.enabled and f.state in states]


def _by_id(paths: Paths, config: Config) -> dict[str, Any]:
    from agentctl_core.plugins import loader

    return {item.id: item for item in loader.discover(paths, config)}


def _installed(found: Mapping[str, Any], plugin_id: str) -> Any:
    if plugin_id not in found:
        raise NotFound(f"no plugin {plugin_id!r}")
    return found[plugin_id]


def _check_new(found: Mapping[str, Any], plugin_id: str) -> None:
    if plugin_id in found:
        source = found[plugin_id].source
        where = source.get("url") or source.get("path") or source.get("kind")
        raise Refused(
            "plugin_conflict",
            f"{plugin_id} is already installed from {where}; remove it first",
        )


def _usable(config: Config, item: Any) -> Any:
    """The manifest of an installed plugin, or why it cannot be switched on."""
    if item.state == "conflict":
        raise Refused("plugin_conflict", item.reason)
    if item.id in config.get("plugins.disabled", []):
        file = _config_file(config, "disabled")
        raise Refused(
            "bad_request",
            f"{item.id} is disabled by [plugins] disabled in {file}; remove it there",
        )
    if item.manifest is None or item.state == "failed":
        raise Refused("bad_request", f"{item.id} cannot load: {item.reason}")
    return item.manifest


def _requirements(
    paths: Paths,
    config: Config,
    found: Mapping[str, Any],
    start: Sequence[Any],
    *,
    cascade: bool,
    asked: set[str],
) -> list[Any]:
    """The manifests of `start` and of all they need; Refused when one cannot serve."""
    from agentctl_core.plugins import manifest

    seen = {m.id: m for m in start}
    queue = list(start)
    while queue:
        m = queue.pop(0)
        if not manifest.fits(INTERFACE_VERSION, m.core):
            raise Refused(
                "missing_prereq",
                f"{m.id} needs core {m.core}, this is {INTERFACE_VERSION}",
            )
        for need, spec in m.requires.items():
            item = found.get(need)
            if item is None:
                raise Refused(
                    "missing_prereq",
                    f"{m.id} requires {need}, which is not installed{_hint(paths, config, need)}",
                )
            dep = _usable(config, item)
            if not manifest.fits(dep.version, spec):
                raise Refused(
                    "missing_prereq", f"{m.id} requires {need} {spec}, which has {dep.version}"
                )
            if not (item.enabled or cascade or need in asked):
                raise Refused(
                    "missing_prereq",
                    f"{m.id} requires {need}, which is disabled; enable it too or use --cascade",
                )
            if need not in seen:
                seen[need] = dep
                queue.append(dep)
    return list(seen.values())


def _hint(paths: Paths, config: Config, plugin_id: str) -> str:
    """How to get a missing plugin, when a cached index knows it."""
    from agentctl_core.plugins import index

    return f"; run actl plugin add {plugin_id}" if index.offered(paths, config, plugin_id) else ""


def _check_commands(manifests: Iterable[Any]) -> None:
    """Refused for a needed command that is missing or whose `check` fails."""
    from agentctl_core.plugins import status

    for m in manifests:
        for need in status.missing_needs(m, {}, run_checks=True)["commands"]:
            if not need.get("optional"):
                why = f" ({need['reason']})" if need.get("reason") else ""
                raise Refused(
                    "missing_prereq",
                    f"{m.id} needs the command {need['name']}{why}; install it or use --force",
                )


def _dependants(found: Mapping[str, Any], ids: Sequence[str], *, cascade: bool) -> list[str]:
    """The enabled plugins outside `ids` that need one of them; Refused without cascade."""
    from agentctl_core.plugins import status

    every = list(found.values())
    others: dict[str, None] = {}
    for ident in ids:
        needed_by = [d for d in status.dependants(every, ident) if d not in ids]
        if needed_by and not cascade:
            raise Refused(
                "dependants",
                f"{ident} is needed by {', '.join(needed_by)}; disable them first or use --cascade",
                dependants=needed_by,
            )
        others.update(dict.fromkeys(needed_by))
    return list(others)


def _running(paths: Paths) -> bool:
    from agentctl_core.plugins import status

    return status.running_state(paths) is not None


def _config_file(config: Config, key: str) -> str:
    """The last config file that sets [plugins] `key`, which is the one in effect."""
    for path in reversed(config.files):
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if key in data.get("plugins", {}):
            return str(path)
    return "your config files"


def _delete_trees(directory: Path, using: set[str]) -> list[str]:
    """Delete a plugin's clone and trees, except the trees a running server has loaded."""
    if directory.is_symlink():
        directory.unlink()
        return []
    if not directory.is_dir():
        return []
    keep = {commit[:12] for commit in using}
    kept = []
    for child in sorted(directory.iterdir()):
        if child.name in keep:
            kept.append(child.name)
        else:
            _delete(child)
    if not kept:
        directory.rmdir()
    return kept


def _delete(path: Path) -> None:
    """Remove a file or a read-only tree without following symlinks."""
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
        return
    for current, _dirs, _files in os.walk(path):  # does not descend into links
        mode = os.stat(current, follow_symlinks=False).st_mode
        os.chmod(current, mode | 0o200)
    shutil.rmtree(path)


def _purge(paths: Paths, plugin_id: str) -> None:
    _delete(paths.plugin_state_dir / plugin_id)

    def forget(data: dict) -> dict | None:
        items = data.get("items")
        if not isinstance(items, dict) or items.pop(plugin_id, None) is None:
            return None
        return data

    settings = paths.state_dir / "settings.json"
    if settings.exists():
        JsonStore(settings).update(forget)
