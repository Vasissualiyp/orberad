"""Which plugin's code is running: what lets a plugin label a start it makes for an agent.

Plugin code is told by its package, `orberad_<id>`, among the callers. This keeps agents from
borrowing a plugin's name with core's commands and tools; it is no defence against a process of
the same user that writes the records itself.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable

PACKAGE = "orberad_"
_installed: set[str] = set()


def note_installed(plugin_ids: Iterable[str]) -> None:
    """The ids of every installed plugin, disabled ones too (the loader says)."""
    _installed.update(plugin_ids)


def acting(surface: str) -> frozenset[str]:
    """The ids of the plugins whose code asks: the surface's and the callers'."""
    found = set()
    if surface.startswith("plugin:"):
        found.add(surface.removeprefix("plugin:"))
    frame = sys._getframe(1)
    while frame is not None:
        package = str(frame.f_globals.get("__name__", "")).partition(".")[0]
        if package.startswith(PACKAGE):
            found.add(package.removeprefix(PACKAGE).replace("_", "-"))
        frame = frame.f_back
    return frozenset(found)


def owner(name: str, code: Iterable[str] = ()) -> str | None:
    """The plugin whose namespace holds `name`: its id, or one followed by "_" or "-" and more.
    Of several the longest; None when no installed or acting plugin has it."""
    wanted = name.replace("-", "_")
    held = [i for i in {*_installed, *code} if f"{wanted}_".startswith(f"{i.replace('-', '_')}_")]
    return max(held, key=len, default=None)
