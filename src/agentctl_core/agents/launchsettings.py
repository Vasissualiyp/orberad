"""What plugins add to a harness's settings file (core.launch_settings), merged for one start.

Only keys the harness names in its optional `plugin_settings_keys` are kept; for two items with
the same key the first in boot order wins. An item that raises, answers something other than a
dict or takes longer than its budget is skipped for that start; a start never fails because of
one.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

from agentctl_core.kernel import log
from agentctl_core.model.types import LaunchSpec

_items: list[Any] = []


def install(items: Iterable[Any]) -> None:
    """The items of core.launch_settings, in boot order; replaces those installed before."""
    _items[:] = list(items)


def install_from(points: Any) -> None:
    """What agents take from the points at boot: these items and the prefixes of core.refs."""
    from agentctl_core.agents.send import install_ref_prefixes

    install(points.items("core.launch_settings"))
    install_ref_prefixes(item.prefix for item in points.items("core.refs"))


def installed() -> tuple[Any, ...]:
    return tuple(_items)


def collect(harness: Any, spec: LaunchSpec) -> dict[str, Any]:
    allowed = frozenset(getattr(harness, "plugin_settings_keys", ()) or ())
    merged: dict[str, Any] = {}
    owners: dict[str, str] = {}
    for item in _items:
        if item.kind != spec.kind:
            continue
        found = _call(item, spec)
        for key, value in (found or {}).items():
            if key not in allowed:
                log.get("agents").warning(
                    "launch settings %s: %s may not set %r; dropped", item.id, spec.kind, key
                )
            elif key in owners:
                log.get("agents").warning(
                    "launch settings %s: %r is set by %s already; dropped",
                    item.id,
                    key,
                    owners[key],
                )
            else:
                merged[key], owners[key] = value, item.id
    return merged


def _call(item: Any, spec: LaunchSpec) -> dict[str, Any] | None:
    started = time.monotonic()
    try:
        found = item.settings(spec)
    except Exception:
        log.get("agents").exception("launch settings %s failed; skipped", item.id)
        return None
    took_ms = (time.monotonic() - started) * 1000
    if took_ms > item.budget_ms:
        log.get("agents").warning(
            "launch settings %s took %.0f ms (budget %d); skipped", item.id, took_ms, item.budget_ms
        )
        return None
    if found is not None and not (
        isinstance(found, dict) and all(isinstance(k, str) for k in found)
    ):
        log.get("agents").warning("launch settings %s gave no dict; skipped", item.id)
        return None
    return found
