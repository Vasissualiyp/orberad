"""`sample-f`: a drag kind of its own and where things may be dropped, sections, a view of the
fleet, badges on machines and a command of one page."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentctl_core.kernel.contrib import AssetBundle

STATIC = Path(__file__).resolve().parent / "static"


class Extension:
    id = "sample-f"
    owner = "sample-f"

    def register(self, api: Any) -> None:
        bundle = AssetBundle(self.owner, str(STATIC / "f"), ("all.js",), "app")
        api.points.contribute("core.assets", bundle)


CONTRIBUTOR = Extension()
