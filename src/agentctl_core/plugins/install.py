"""Add a plugin from git, update it, go back and prune: what was shown is what is installed.

A fetch reads one blob, plugin.toml, and nothing of a plugin runs before the person agreed.
An install writes the lock once, after every check and the trial boot; until then a failure
leaves the lock and the trees as they were.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore, ensure_dir
from agentctl_core.plugins import gitsafe, gittree, loader, lock, manifest, ops
from agentctl_core.plugins import notice as notices
from agentctl_core.plugins import trial as trials
from agentctl_core.plugins.gitsafe import Source
from agentctl_core.plugins.manifest import Manifest

LEFTOVER_AGE_S = 3600.0  # younger unfinished files may still be in use
_TREE_NAME = re.compile(r"[0-9a-f]{12}\Z")


def fetch_notice(
    paths: Paths,
    config: Config,
    source: Source,
    *,
    kind: str = "add",
    index_id: str = "",
) -> dict:
    """Fetch, read only plugin.toml and describe it. `index_id` is what an index called it."""
    with _serialised(paths):
        repo = _incoming(paths, source.url)
        commit = gitsafe.fetch(repo, source)
        os.utime(repo.parent)  # in use: not for the next prune
        return notices.describe(paths, config, repo, source, commit, kind=kind, index_id=index_id)


def install(
    paths: Paths,
    config: Config,
    notice: dict,
    *,
    trial: ops.Trial | None,
    force: bool = False,
) -> dict:
    """Install exactly the commit and manifest of the notice."""
    if notice["kind"] != "add":
        raise Refused("bad_request", "that notice is not for an installation")
    with _serialised(paths):
        repo = _incoming(paths, notice["source"]["url"])
        m = notices.agreed(repo, notice)
        done = _switch(paths, config, repo, m, notice, trial=trial, force=force)
        _keep_clone(paths, repo, m.id)
        _prune(paths)
    return done


def update(paths: Paths, config: Config, notice: dict, *, trial: ops.Trial | None) -> dict:
    if notice["kind"] != "update":
        raise Refused("bad_request", "that notice is not for an update")
    with _serialised(paths):
        manifest.check_id(notice["id"])
        repo = _clone(paths, notice["id"])
        m = notices.agreed(repo, notice)
        done = _switch(paths, config, repo, m, notice, trial=trial, force=False)
        _prune(paths)
    return done


def check_updates(
    paths: Paths, config: Config, ids: Sequence[str] = (), *, ref: str = ""
) -> list[dict]:
    """A notice for each plugin whose source has another commit; no ids: every git plugin."""
    out = []
    with _serialised(paths):
        for plugin_id in ids or git_ids(paths):
            entry = notices.git_entry(paths, plugin_id)
            url = entry["source"]["url"]
            wanted = ref or entry["source"].get("ref", "")
            source = gitsafe.parse_source(url, ref=wanted, allow_local=True)
            repo = _clone(paths, plugin_id)
            commit = gitsafe.fetch(repo, source)
            if commit != entry["commit"]:
                kwargs = {"kind": "update", "index_id": plugin_id}
                out.append(notices.describe(paths, config, repo, source, commit, **kwargs))
    return out


def rollback(
    paths: Paths,
    config: Config,
    plugin_id: str,
    *,
    to: str = "",
    trial: ops.Trial | None,
) -> dict:
    """Make a kept earlier version current again."""
    manifest.check_id(plugin_id)
    with _serialised(paths):
        entry = notices.git_entry(paths, plugin_id)
        past = _chosen(plugin_id, entry.get("previous", []), to)
        repo = _clone(paths, plugin_id)
        dest = lock.tree_dir(paths, plugin_id, past["commit"])
        m = manifest.read(dest) if _intact(dest, past["tree"]) else None
        if m is None:
            blob = gitsafe.read_blob(repo, past["commit"], manifest.FILE)
            m = manifest.parse(blob.decode("utf-8", "replace"), root=dest)
        old = {
            "id": plugin_id,
            "kind": "update",
            "commit": past["commit"],
            "source": entry["source"],
            "update": {"from": {"commit": entry["commit"]}},
        }
        # Commands are not checked: going back must work when a newer version broke things.
        _switch(paths, config, repo, m, old, trial=trial, force=True, expect=past["tree"])
        _prune(paths)
    return {
        "id": plugin_id,
        "from": entry["commit"],
        "to": past["commit"],
        "restart": ops._running(paths),
    }


def prune(paths: Paths) -> list[str]:
    """Delete old leftovers and the trees nothing names or runs; the deleted directories."""
    with _serialised(paths):
        return _prune(paths)


def _serialised(paths: Paths) -> Any:
    """One install or prune at a time: a tree not yet in the lock must not look left over."""
    return JsonStore(paths.plugins_dir / "install").lock()


def _incoming(paths: Paths, url: str) -> Path:
    name = hashlib.sha256(url.encode()).hexdigest()[:12]
    return paths.plugins_dir / ".incoming" / name / "repo.git"


def _clone(paths: Paths, plugin_id: str) -> Path:
    return paths.plugins_dir / plugin_id / "repo.git"


def _switch(
    paths: Paths,
    config: Config,
    repo: Path,
    m: Manifest,
    shown: dict,
    *,
    trial: ops.Trial | None,
    force: bool,
    expect: str = "",
) -> dict:
    """Check, export, try and write the lock: make `shown["commit"]` the current version.

    A plugin that is switched off is not tried, so none of its code runs.
    """
    before = {f.id: f for f in loader.discover(paths, config)}
    old = lock.entry(paths, m.id)
    previous = (shown.get("update") or {}).get("from", {}).get("commit")
    active = (old is None or bool(old.get("enabled"))) and m.id not in config.get(
        "plugins.disabled", []
    )
    if active:
        ops._requirements(paths, config, before, [m], cascade=False, asked=set())
        if not force:
            ops._check_commands([m])
    dest = lock.tree_dir(paths, m.id, shown["commit"])
    created = not _clear_damaged(paths, m.id, dest, shown["commit"])
    try:
        # A kept tree that is what was installed needs no clone to go back to.
        kept = expect and _intact(dest, expect)
        digest = expect if kept else gittree.export(repo, shown["commit"], dest)
        if expect and digest != expect:
            raise Refused("notice_changed", f"the files of {m.id} are not the ones installed")
        fields = {
            "source": {key: shown["source"][key] for key in ("kind", "url", "ref")},
            "commit": shown["commit"],
            "tree": digest,
            "version": m.version,
            "installed": iso(),
            "trial": None,
        }
        python = ops._python(paths, config, _others(before, m.id), [m]) if active else None
        change = _writing(m.id, fields, previous, python)
        _check_loads(paths, config, before, m.id, change)
        if active and trials.checked(paths, before, [m.id], change, trial):
            fields["trial"] = {"ok": True, "at": iso(), "reason": ""}
        lock.update(paths, change)
    except BaseException:
        if created:
            _discard(dest)
        raise
    return {
        "id": m.id,
        "commit": shown["commit"],
        "version": m.version,
        "restart": ops._running(paths),
    }


def _clear_damaged(paths: Paths, plugin_id: str, dest: Path, commit: str) -> bool:
    """Whether a good tree (or one a server runs) is there already; a broken one is deleted."""
    if not dest.exists():
        return False
    if commit in lock.in_use(paths).get(plugin_id, set()) or _intact(dest):
        return True
    ops._delete(dest)
    return False


def _intact(tree: Path, digest: str = "") -> bool:
    try:
        marker = (tree / lock.MARKER).read_text(encoding="utf-8").strip()
        return marker == (digest or marker) == lock.tree_digest(tree)
    except (OSError, UnicodeDecodeError):
        return False


def _discard(dest: Path) -> None:
    if dest.exists():
        ops._delete(dest)
    with contextlib.suppress(OSError):  # only when nothing else is in it
        dest.parent.rmdir()


def _others(before: dict, plugin_id: str) -> dict:
    """What is installed without the version that is being replaced."""
    return {ident: item for ident, item in before.items() if ident != plugin_id}


def _writing(
    plugin_id: str, fields: dict, previous: str | None, python: dict | None
) -> Callable[[dict], dict]:
    """The one change of the lock, for the trial and then for real.

    `previous` is the commit that was current when this was decided, None for a new plugin.
    """

    def change(data: dict) -> dict:
        old = data["plugins"].get(plugin_id)
        if previous is None and old is not None:
            raise Refused("plugin_conflict", f"{plugin_id} is already installed")
        if previous is not None and (old or {}).get("commit") != previous:
            raise Refused("notice_changed", f"{plugin_id} changed meanwhile; look again")
        lock.replacing(plugin_id, {**fields, "enabled": (old or {}).get("enabled", True)})(data)
        if python is not None:
            data["python"] = python
        return data

    return change


def _check_loads(
    paths: Paths,
    config: Config,
    before: dict,
    plugin_id: str,
    change: Callable[[dict], dict],
) -> None:
    """Refused when the boot would leave out this plugin, or one that loads now (a trial boot
    never sees those: nothing of them is run). No plugin code is imported."""
    path = trials.candidate(paths, change)
    try:
        after = loader.discover(paths, config, lock_path=path)
    finally:
        path.unlink(missing_ok=True)
    for item in after:
        target = item.id == plugin_id
        was_loading = item.id in before and before[item.id].state == "load"
        if item.state in ("load", "disabled") or not (target or was_loading):
            continue
        code = "missing_prereq" if item.state in ("blocked", "needs-sync") else "bad_request"
        raise Refused(code, f"{item.id} would not load: {item.reason}; nothing was changed")


def _keep_clone(paths: Paths, repo: Path, plugin_id: str) -> None:
    target = _clone(paths, plugin_id)
    if target.exists():
        shutil.rmtree(target)
    ensure_dir(target.parent)
    repo.rename(target)
    shutil.rmtree(repo.parent)


def git_ids(paths: Paths) -> list[str]:
    entries = lock.read(paths)["plugins"]
    return sorted(i for i, e in entries.items() if e.get("source", {}).get("kind") == "git")


def _chosen(plugin_id: str, previous: list[dict], to: str) -> dict:
    if not previous:
        raise Refused("bad_request", f"{plugin_id} has no earlier version to go back to")
    if not to:
        return previous[0]
    hits = [p for p in previous if len(to) >= 7 and p["commit"].startswith(to)]
    if len(hits) != 1:
        kept = ", ".join(p["commit"][:12] for p in previous)
        raise Refused("bad_request", f"--to names one of the kept commits (7 or more): {kept}")
    return hits[0]


def _old(path: Path) -> bool:
    return time.time() - path.lstat().st_mtime > LEFTOVER_AGE_S


def _prune(paths: Paths) -> list[str]:
    root = paths.plugins_dir
    if not root.is_dir():
        return []
    entries = lock.read(paths)["plugins"]
    using = lock.in_use(paths)
    # what an install or a trial boot that was killed left behind
    doomed = [p for p in [*root.glob(".incoming/*"), *root.glob(".candidate-*")] if _old(p)]
    # A lock that could not be read was set aside and reads as empty: what it named stays.
    lost = any(root.glob("lock.json.corrupt-*"))
    for directory in sorted(root.iterdir()):
        if not manifest.ID_RE.match(directory.name) or directory.is_symlink():
            continue
        # Not in the lock: removed, so only trees a server still ran are left, and no clone.
        unknown = directory.name not in entries
        if unknown and (lost or (directory / "repo.git").exists()):
            continue
        entry = entries.get(directory.name, {})
        named = {entry.get("commit"), *(p.get("commit") for p in entry.get("previous", []))}
        keep = {c[:12] for c in named | using.get(directory.name, set()) if c}
        for child in sorted(directory.iterdir()):
            unfinished = child.name.startswith(".tmp-") and _old(child)
            stale = _TREE_NAME.match(child.name) and child.name not in keep
            if unfinished or stale:
                doomed.append(child)
    for path in doomed:
        ops._delete(path)
    gone = [str(path) for path in doomed]
    if (root / ".python").is_dir():
        from agentctl_core.plugins import pydeps

        gone += pydeps.prune(paths)
    return gone
