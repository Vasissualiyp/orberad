"""web.json: what a running server says about itself. `actl web restart`, `plugin ls`, `doctor`
and prune read it."""

from __future__ import annotations

import os
import threading
from typing import Any

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.codec import to_dict
from agentctl_core.plugins import safe
from agentctl_core.web.context import AppContext


class StateFile:
    def __init__(self, paths: Paths) -> None:
        self.store = JsonStore(paths.state_dir / "web.json")
        self._lock = threading.Lock()
        self._data: dict[str, Any] | None = None

    def write(self, **fields: Any) -> None:
        with self._lock:
            self._data = {**(self._data or {}), **fields}
            self.store.write(self._data)

    def update(self, **fields: Any) -> None:
        with self._lock:
            if self._data is not None:
                self._data.update(fields)
                self.store.write(self._data)

    def remove(self) -> None:
        with self._lock:
            self._data = None
            self.store.remove()


def started(
    context: AppContext, urls: list[str], *, fixture: bool, workers: list
) -> dict[str, Any]:
    """web.json of a server that has just begun to serve."""
    safe_mode, why = safe.decide(context.paths, os.environ, "web")
    return {
        "pid": os.getpid(),
        "urls": urls,
        "epoch": context.epoch,
        "started": iso(context.clock.now()),
        "boot": to_dict(context.report),
        "fixture": bool(fixture),
        "workers": workers,
        "exposure": context.auth.plan.cls,
        "public_url": context.auth.plan.public_url,
        "bad_hosts": [],
        "plugins": loaded_plugins(context.paths),
        "safe": safe_mode,
        "safe_reason": why,
        "setup": context.auth.setup is not None,
    }


def loaded_plugins(paths: Paths) -> dict[str, dict[str, Any]]:
    """web.json "plugins": what this process loaded, so that others see what waits for it."""
    from agentctl_core.plugins import loader, lock

    result, entries = loader.last(), lock.read(paths)["plugins"]
    return {
        f.id: {
            "commit": f.commit,
            "version": f.manifest.version,
            "tree": entries.get(f.id, {}).get("tree"),
        }
        for f in (result.found if result else [])
        if f.state == "load"
    }
