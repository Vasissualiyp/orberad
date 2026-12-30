"""One row for each plugin: what `ls`, `info`, `doctor` and the web page show."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from agentctl_core import INTERFACE_VERSION
from agentctl_core.kernel.config import Config, merge
from agentctl_core.kernel.contrib import BootEntry
from agentctl_core.kernel.errors import NotFound, StoreError
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import loader

if TYPE_CHECKING:
    from agentctl_core.plugins.loader import Found
    from agentctl_core.plugins.manifest import Manifest

CHECK_TIMEOUT_S = 5.0


def rows(
    paths: Paths,
    config: Config,
    *,
    running: dict | None = None,
    report: Sequence[BootEntry] = (),
    settings_owners: Collection[str] = (),
) -> list[dict]:
    """Sorted by id; `running` is running_state() of the server, `report` a boot report."""
    found = loader.discover(paths, config)
    entries: dict[str, dict] = {}
    if any(f.source["kind"] != "config" for f in found):
        from agentctl_core.plugins import lock

        entries = lock.read(paths).get("plugins", {})
    out = []
    for plugin in found:
        entry = entries.get(plugin.id, {}) if plugin.source["kind"] != "config" else {}
        row = _row(paths, config, plugin, entry, found)
        _resolve(row, plugin, running, report)
        row["has_settings"] = plugin.id in settings_owners
        where_to_set(row, settings_owners)
        row["settings_note"] = settings_note(
            config, plugin.id, plugin.manifest, row["has_settings"]
        )
        out.append(row)
    loaded = (running or {}).get("plugins") or {}
    out += [_removed(i, loaded[i]) for i in loaded.keys() - {f.id for f in found}]
    return sorted(out, key=lambda row: row["id"])


def where_to_set(row: dict, settings_owners: Collection[str]) -> None:
    """`in_file` on a missing service whose setting no page changes: `settings_owners` given as a
    mapping names each owner's changeable settings."""
    if isinstance(settings_owners, Mapping) and row["has_settings"]:
        for service in row["missing"]["services"]:
            service["in_file"] = service["setting"] not in settings_owners[row["id"]]


def settings_note(config: Config, plugin_id: str, m: Manifest | None, editable: bool) -> str:
    """ "Set in config.toml" for a plugin whose settings no page edits, when it has any: a
    `[plugins.<id>]` section, or a service that names a setting."""
    if editable:
        return ""
    named = m is not None and any(s.setting for s in m.services)
    return "Set in config.toml" if named or config.get(f"plugins.{plugin_id}") is not None else ""


def row(paths: Paths, config: Config, plugin_id: str, **kw: Any) -> dict:
    for found in rows(paths, config, **kw):
        if found["id"] == plugin_id:
            return found
    raise NotFound(f"no plugin {plugin_id}")


def dependants(found: Sequence[Found], plugin_id: str) -> list[str]:
    """The enabled ids that require `plugin_id`, directly or through others."""
    live = [f for f in found if f.manifest and f.enabled]
    wanted, more = {plugin_id}, True
    while more:
        new = {f.id for f in live if wanted.intersection(f.manifest.requires)} - wanted
        wanted |= new
        more = bool(new)
    return sorted(wanted - {plugin_id})


def missing_needs(m: Manifest, settings: Mapping[str, Any], *, run_checks: bool = False) -> dict:
    """The [system] commands and services that are not there. A service is only text unless it
    names a setting; `run_checks` also runs the commands' own checks, so ask the person first."""
    commands = [
        {"name": c.name, "reason": c.reason, "optional": c.optional}
        for c in m.commands
        if not _usable(c.name, c.check if run_checks else ())
    ]
    services = [
        {"name": s.name, "reason": s.reason, "setting": s.setting, "optional": s.optional}
        for s in m.services
        if s.setting and settings.get(s.setting) in (None, "")
    ]
    return {"commands": commands, "services": services}


def running_state(paths: Paths) -> dict | None:
    """What web.json says of a running server; None when no server runs. "plugins" is None when
    the server does not record what it loaded."""
    try:
        data = JsonStore(paths.state_dir / "web.json").read()
    except StoreError:  # written by a newer program, or unreadable: `doctor` says so
        return None
    pid = data.get("pid")
    if not isinstance(pid, int) or pid <= 0 or not alive(pid):
        return None
    return {
        "pid": pid,
        "plugins": data.get("plugins"),
        "safe": bool(data.get("safe")),
        "safe_reason": str(data.get("safe_reason") or ""),
    }


def doctor_rows(
    paths: Paths,
    config: Config,
    *,
    report: Sequence[BootEntry] = (),
    running: dict | None = None,
) -> list[dict]:
    """[{"id", "status", "detail", "fix"}] for what is wrong with the plugins."""
    running = running or running_state(paths)
    found = rows(paths, config, running=running, report=report)
    out = []
    if running and running["safe"]:
        out.append(_safe_check(running["safe_reason"]))
    elif os.environ.get("ACTL_SAFE") == "1":
        out.append(_safe_check("ACTL_SAFE=1"))
    by_id = {r["id"]: r for r in found}
    for plugin in found:
        ident, state = plugin["id"], plugin["state"]
        if state not in ("ok", "disabled", "safe"):
            status = "fail" if state in ("failed", "conflict", "blocked", "needs-sync") else "warn"
            detail = f"{ident}: {state}, {plugin['reason']}"
            out.append(_check(ident, status, detail, _fix(plugin, by_id)))
        names = [c["name"] for c in plugin["missing"]["commands"] if not c["optional"]]
        if names and state != "disabled":
            detail = f"{ident}: missing commands: {', '.join(names)}"
            out.append(_check(ident, "warn", detail, f"install {', '.join(names)}"))
    return [check for n, check in enumerate(out) if check not in out[:n]]


def _check(plugin_id: str, status: str, detail: str, fix: str) -> dict:
    return {"id": f"plugin.{plugin_id}", "status": status, "detail": detail, "fix": fix}


def _safe_check(reason: str) -> dict:
    fix = "fix or disable the plugin at fault, then restart without safe mode"
    return {"id": "plugins", "status": "warn", "detail": f"safe mode: {reason}", "fix": fix}


def _fix(plugin: dict, by_id: Mapping[str, dict]) -> str:
    """The command that repairs what is wrong with this row."""
    ident, state = plugin["id"], plugin["state"]
    if state == "needs-sync" or "Python package" in plugin["reason"]:
        return "actl plugin sync"
    if state == "conflict":
        return f"remove one: actl plugin remove {ident}, or edit [plugins] paths"
    if state in ("failed", "skipped"):
        return f"actl plugin check {ident}, or actl plugin disable {ident}"
    if state == "pending":
        return "actl web restart"
    for need in plugin["requires"]:
        if need["id"] != "core" and not need["ok"]:
            other = by_id.get(need["id"])
            if other is None:
                return f"actl plugin add {need['id']}"
            verb = "enable" if other["state"] == "disabled" else "update"
            return f"actl plugin {verb} {need['id']}"
    return f"actl plugin update {ident}"


def _row(paths: Paths, config: Config, plugin: Found, entry: dict, found: Sequence[Found]) -> dict:
    """The row as the installation says it; _resolve adds what the server says."""
    m = plugin.manifest
    needs = missing_needs(m, _settings(paths, config, plugin.id)) if m else None
    needs = needs or {"commands": [], "services": []}
    python_missing = m and plugin.state in ("needs-sync", "blocked") and "Python" in plugin.reason
    absent = [i for i in (m.requires if m else ()) if i not in {f.id for f in found}]
    return {
        "id": plugin.id,
        "name": m.name if m else plugin.id,
        "version": m.version if m else entry.get("version", ""),
        "description": m.description if m else "",
        "license": m.license if m else "",
        "state": "ok" if plugin.state == "load" else plugin.state,
        "reason": plugin.reason,
        "enabled": plugin.enabled,
        "source": dict(plugin.source),
        "commit": plugin.commit,
        "installed": entry.get("installed"),
        "requires": _requires(m, found) if m else [],
        "missing": {
            "plugins": [_wanted(paths, config, i) for i in absent],
            **needs,
            "python": list(m.python) if python_missing else [],
        },
        "dependants": dependants(found, plugin.id),
        "previous": [
            {"commit": p.get("commit"), "version": p.get("version")}
            for p in entry.get("previous", [])
        ],
        "loaded": None,
        "restart": False,
        "trial": entry.get("trial"),
    }


def _resolve(row: dict, plugin: Found, running: dict | None, report: Sequence[BootEntry]) -> None:
    loaded = (running or {}).get("plugins")
    ran = loaded.get(plugin.id) if loaded is not None else None
    if ran is not None:
        row["loaded"] = {"commit": ran.get("commit"), "version": ran.get("version")}
    if plugin.state != "load":
        row["restart"] = ran is not None
    elif running and running.get("safe"):
        row["state"], row["reason"] = "safe", "safe mode: plugins are not loaded"
    elif loaded is not None and (ran is None or ran.get("commit") != plugin.commit):
        row.update(state="pending", reason="restart to apply", restart=True)
    else:
        for status in ("failed", "skipped"):
            hit = next((e for e in report if e.owner == plugin.id and e.status == status), None)
            if hit:
                row["state"], row["reason"] = status, hit.reason
                break


def _removed(plugin_id: str, ran: Mapping[str, Any]) -> dict:
    """A plugin the server still runs although it is no longer installed."""
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": ran.get("version", ""),
        "description": "",
        "license": "",
        "state": "pending",
        "reason": "removed; restart to apply",
        "enabled": False,
        "source": {},
        "commit": None,
        "installed": None,
        "requires": [],
        "missing": {"plugins": [], "commands": [], "services": [], "python": []},
        "dependants": [],
        "has_settings": False,
        "settings_note": "",
        "previous": [],
        "loaded": {"commit": ran.get("commit"), "version": ran.get("version")},
        "restart": True,
        "trial": None,
    }


def _requires(m: Manifest, found: Sequence[Found]) -> list[dict]:
    from agentctl_core.plugins import manifest

    core_ok = manifest.fits(INTERFACE_VERSION, m.core)
    out = [{"id": "core", "range": m.core, "have": INTERFACE_VERSION, "ok": core_ok}]
    by_id = {f.id: f for f in found}
    for other, spec in m.requires.items():
        dep = by_id.get(other)
        have = dep.manifest.version if dep and dep.manifest else None
        fits = have is not None and manifest.fits(have, spec)
        out.append({"id": other, "range": spec, "have": have, "ok": fits and dep.state == "load"})
    return out


def _wanted(paths: Paths, config: Config, plugin_id: str) -> dict:
    """A plugin that is not installed, with its URL when a cached index knows it."""
    from agentctl_core.plugins import index

    url = index.offered(paths, config, plugin_id)
    return {"id": plugin_id, "url": url} if url else {"id": plugin_id}


def _settings(paths: Paths, config: Config, plugin_id: str) -> dict:
    """The plugin's merged settings, as its Api.settings would have them."""
    try:
        items = JsonStore(paths.state_dir / "settings.json").read().get("items")
    except StoreError:  # unreadable: `doctor` says so; the config alone counts here
        items = None
    changed = items.get(plugin_id) if isinstance(items, dict) else None
    base = config.section(f"plugins.{plugin_id}")
    return merge(base, changed if isinstance(changed, dict) else {})


def _usable(command: str, check: Sequence[str]) -> bool:
    if shutil.which(command) is None:
        return False
    if not check:
        return True
    try:
        done = subprocess.run(
            list(check),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=CHECK_TIMEOUT_S,
            check=False,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def alive(pid: int) -> bool:
    """Whether the process runs; one that ended and waits for its parent (a zombie) does not."""
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            return handle.read().rpartition(b")")[2].split()[:1] != [b"Z"]
    except OSError:  # no /proc: what kill said
        return True
