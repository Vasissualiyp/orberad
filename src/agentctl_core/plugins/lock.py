"""<data>/plugins/lock.json: which plugins are installed, at which version, and enabled or not.

Standard library only: it runs at boot.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable, Iterable
from pathlib import Path

from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore

MARKER = ".actl-tree"
KEPT_VERSIONS = 2  # previous ones; with the current that keeps three
_KNOWN = ("source", "commit", "tree", "version", "enabled", "installed", "previous", "trial")
_PAST = ("commit", "tree", "version", "installed")


def _empty() -> dict:
    return {"plugins": {}, "overrides": {}, "python": {}}


def store(paths: Paths) -> JsonStore:
    return JsonStore(paths.plugins_dir / "lock.json", default=_empty)


def read(paths: Paths) -> dict:
    return {**_empty(), **store(paths).read()}


def entry(paths: Paths, plugin_id: str) -> dict | None:
    return read(paths)["plugins"].get(plugin_id)


def tree_dir(paths: Paths, plugin_id: str, commit: str) -> Path:
    return paths.plugins_dir / plugin_id / commit[:12]


def _raise(error: OSError) -> None:
    raise error


def tree_digest(root: Path) -> str:
    """ "sha256:..." over mode, content hash and path of every regular file of a tree.

    The marker, `__pycache__` directories and *.pyc files are left out: the installer byte-compiles
    a tree after writing it, and byte code differs between interpreters.
    """
    lines = []
    for directory, dirs, names in os.walk(root, onerror=_raise):
        dirs[:] = [name for name in dirs if name != "__pycache__"]
        for name in names:
            path = Path(directory, name)
            relative = os.fsencode(path.relative_to(root).as_posix())
            info = path.lstat()
            skipped = relative == MARKER.encode() or name.endswith(".pyc")
            if skipped or not stat.S_ISREG(info.st_mode):
                continue
            with path.open("rb") as handle:
                content = hashlib.file_digest(handle, "sha256").hexdigest()
            mode = b"755" if info.st_mode & stat.S_IXUSR else b"644"
            lines.append((relative, b"%s %s %s\n" % (mode, content.encode(), relative)))
    whole = hashlib.sha256(b"".join(line for _, line in sorted(lines)))
    return f"sha256:{whole.hexdigest()}"


def update(paths: Paths, change: Callable[[dict], dict | None]) -> dict:
    """One locked, atomic write; `change` sees every top-level key, even of an older file."""
    return {**_empty(), **store(paths).update(lambda data: change({**_empty(), **data}))}


def enabling(ids: Iterable[str], enabled: bool) -> Callable[[dict], dict]:
    """The change that switches plugins; an id without a lock entry gets an override."""
    wanted = tuple(ids)

    def change(data: dict) -> dict:
        for plugin_id in wanted:
            table = "plugins" if plugin_id in data["plugins"] else "overrides"
            data[table][plugin_id] = {**data[table].get(plugin_id, {}), "enabled": enabled}
        return data

    return change


def set_enabled(paths: Paths, ids: Iterable[str], enabled: bool) -> dict:
    """One write for all ids."""
    return update(paths, enabling(ids, enabled))


def put(paths: Paths, plugin_id: str, new: dict) -> dict:
    """Replace an entry; a change of commit moves the old current one into `previous`."""
    return update(paths, replacing(plugin_id, new))


def replacing(plugin_id: str, new: dict) -> Callable[[dict], dict]:
    """The change of `put`."""

    def change(data: dict) -> dict:
        old = data["plugins"].get(plugin_id) or {}
        unknown = {key: value for key, value in old.items() if key not in _KNOWN}
        merged = {**unknown, **new}
        merged.setdefault("previous", old.get("previous", []))
        if old and old.get("commit") != new.get("commit"):
            past = [{key: old.get(key) for key in _PAST}] if old.get("commit") else []
            past += old.get("previous", [])
            # A rollback makes an older commit current again: it is no longer "previous".
            merged["previous"] = [p for p in past if p.get("commit") != new.get("commit")][
                :KEPT_VERSIONS
            ]
        data["plugins"][plugin_id] = merged
        return data

    return change


def drop(paths: Paths, plugin_id: str) -> dict:
    def change(data: dict) -> dict | None:
        return data if data["plugins"].pop(plugin_id, None) is not None else None

    return update(paths, change)


def in_use(paths: Paths) -> dict[str, set[str]]:
    """id -> commits the running server has loaded (web.json "plugins") or, while it starts and
    has not written web.json yet, is loading (the start marker); {} without a server."""
    from agentctl_core.plugins import safe, status

    loaded = (status.running_state(paths) or {}).get("plugins")
    out: dict[str, set[str]] = {}
    for plugin_id, item in (loaded if isinstance(loaded, dict) else {}).items():
        if isinstance(item, dict) and isinstance(item.get("commit"), str):
            out.setdefault(plugin_id, set()).add(item["commit"])
    for plugin_id, commit in safe.loading(paths).items():
        out.setdefault(plugin_id, set()).add(commit)
    return out
