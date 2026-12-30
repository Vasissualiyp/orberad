"""`sample-e`: a second design, a look chosen like a theme, with drawn sizes of its own."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentctl_core.kernel.contrib import AssetBundle, Theme

STATIC = Path(__file__).resolve().parent / "static" / "e"


class Extension:
    id = "sample-e"
    owner = "sample-e"

    def register(self, api: Any) -> None:
        api.points.contribute(
            "core.assets", AssetBundle(self.owner, str(STATIC), ("look.js",), "app")
        )
        api.points.contribute(
            "core.themes",
            Theme(
                "sample-e",
                "Sample look",
                "look.css",
                kind="look",
                extra=("more.css",),
                light=("light.css",),
                dark=("dark.css",),
            ),
        )


CONTRIBUTOR = Extension()
