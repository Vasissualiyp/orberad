"""Safe mode, and the start marker of the web server that turns it on.

<state>/web-start.json says how far the server's last start came. A server that dies while it
loads plugins leaves the phase "loading" behind, and the next one then loads none.

Standard library only: it runs at boot.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore

_ENV_REASON = "ACTL_SAFE=1"


def _store(paths: Paths) -> JsonStore:
    return JsonStore(paths.state_dir / "web-start.json")


def decide(paths: Paths, env: Mapping[str, str], surface: str) -> tuple[bool, str]:
    """(safe mode, why). The web server goes by the marker its own `begin` wrote."""
    if surface == "web":
        marker = _store(paths).read()
        if marker.get("pid") == os.getpid():
            return bool(marker.get("safe")), str(marker.get("reason") or "")
    asked = env.get("ACTL_SAFE") == "1"
    return asked, _ENV_REASON if asked else ""


def begin(paths: Paths) -> None:
    """Before the server loads anything; only the holder of web.lock may call it."""

    def change(old: dict) -> dict:
        safe, reason = os.environ.get("ACTL_SAFE") == "1", ""
        if safe:
            reason = _ENV_REASON
        elif old.get("phase") == "loading" and _gone(old.get("pid"), old.get("ticks")):
            safe = True
            reason = (
                "the last start of the server stopped while loading plugins "
                f"(at {old.get('started')})"
            )
        return {
            "pid": os.getpid(),
            "ticks": _ticks(os.getpid()),
            "started": iso(),
            "phase": "loading",
            "safe": safe,
            "reason": reason,
            # what it is about to load, which prune and remove keep (lock.in_use)
            "plugins": {} if safe else _about_to_load(paths),
        }

    _store(paths).update(change)


def loading(paths: Paths) -> dict[str, str]:
    """id -> commit of what a server that is loading plugins now is loading; {} if none is."""
    marker = _store(paths).read()
    plugins = marker.get("plugins")
    if marker.get("phase") != "loading" or not isinstance(plugins, dict):
        return {}
    pid = marker.get("pid")
    if pid != os.getpid() and _gone(pid, marker.get("ticks")):
        return {}
    return {k: v for k, v in plugins.items() if isinstance(k, str) and isinstance(v, str)}


def _about_to_load(paths: Paths) -> dict[str, str]:
    from agentctl_core.kernel import config
    from agentctl_core.plugins import loader

    try:
        found = loader.discover(paths, config.load(paths))
    except Exception:  # the boot says what is wrong; the marker must be written
        return {}
    return {f.id: f.commit for f in found if f.commit and f.state == "load"}


def _ticks(pid: object) -> str:
    """When the process started, in clock ticks since boot ("" without /proc): a pid that was
    used again belongs to a process with another start."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            return handle.read().rpartition(b")")[2].split()[19].decode()
    except (OSError, IndexError):
        return ""


def up(paths: Paths) -> None:
    """The server serves: whatever ends it from now on is no failed start."""

    def change(marker: dict) -> dict | None:
        return {**marker, "phase": "up"} if marker.get("pid") == os.getpid() else None

    _store(paths).update(change)


def end(paths: Paths) -> None:
    _store(paths).remove()


def _gone(pid: object, ticks: object = "") -> bool:
    """Whether the process that wrote a marker is over. Our own pid is an earlier process's too:
    a server that restarts itself takes its marker away first. A marker's start time that is
    not the process's own means its pid was used again (older markers have none)."""
    from agentctl_core.plugins.status import alive  # not at boot: it brings the loader along

    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid() or not alive(pid):
        return True
    return bool(ticks) and ticks != _ticks(pid)
