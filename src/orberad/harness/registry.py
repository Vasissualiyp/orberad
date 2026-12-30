"""The known harnesses. Built-in ones are imported only when first asked for."""

from __future__ import annotations

import importlib
from collections.abc import Iterable, Mapping
from types import MappingProxyType

from orberad.harness.base import Harness
from orberad.kernel.errors import HarnessError, NotFound

BUILTIN: Mapping[str, str] = MappingProxyType(
    {
        "claude": "orberad.harness.claude:HARNESS",
        "fake": "orberad.harness.fake:HARNESS",
        "codex": "orberad.harness.codex:HARNESS",
        "opencode": "orberad.harness.opencode:HARNESS",
    }
)

_installed: dict[str, Harness] = {}
_cache: dict[str, Harness] = {}


def get(kind: str) -> Harness:
    """The harness of `kind`; NotFound for an unknown one."""
    found = _installed.get(kind) or _cache.get(kind)
    if found is not None:
        return found
    target = BUILTIN.get(kind)
    if target is None:
        raise NotFound(f"unknown harness kind: {kind!r}")
    module, _, attribute = target.partition(":")
    found = _cache[kind] = getattr(importlib.import_module(module), attribute)
    return found


def kinds() -> tuple[str, ...]:
    """Built-in kinds, then installed ones."""
    return (*BUILTIN, *_installed)


def install(items: Iterable[Harness]) -> None:
    """Add contributed harnesses. A kind that already exists is refused and nothing is added,
    unless the item is the very object known under that kind: that does nothing."""
    added: dict[str, Harness] = {}
    for item in items:
        known = added.get(item.id) or _installed.get(item.id)
        if known is None and item.id in BUILTIN:
            known = get(item.id)
        if known is item:
            continue
        if known is not None:
            raise HarnessError(f"harness kind {item.id!r} exists already")
        added[item.id] = item
    _installed.update(added)
