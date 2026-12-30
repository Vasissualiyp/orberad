"""The built-in harnesses, contributed like any plugin's."""

from __future__ import annotations

from typing import Any

from agentctl_core.harness import registry


class Harnesses:
    id = "core.harnesses"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        # The registry's own objects: installing them again after boot then does nothing.
        for kind in registry.BUILTIN:
            api.points.contribute("core.harnesses", registry.get(kind))
