"""The past of the fleet: `query(scope, window, kinds, limit)` and `lanes(scope, window, res)`.

`query` and `lanes` here are those functions, although modules of the same names lie beside them;
take names out of the modules with `from agentctl_core.timeline.lanes import ...`.
"""

from __future__ import annotations

import sys
from types import ModuleType
from typing import Any

from agentctl_core.timeline.remote import lanes, query

__all__ = ["lanes", "query"]


class _Package(ModuleType):
    def __setattr__(self, name: str, value: Any) -> None:
        # Importing a submodule binds it here; that must not replace the function of its name.
        if name in __all__ and isinstance(value, ModuleType):
            return
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _Package
