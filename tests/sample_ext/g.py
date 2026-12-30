"""`sample-g`: docks, items of the status place, and a settings property of the config files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentctl_core.kernel.contrib import AssetBundle, SettingsSchema

STATIC = Path(__file__).resolve().parent / "static"
SCHEMA = {
    "type": "object",
    "properties": {
        "address": {"type": "string", "title": "Server address", "x-file-only": True},
        "words": {"type": "string", "title": "Words"},
    },
}


class Extension:
    id = "sample-g"
    owner = "sample-g"

    def register(self, api: Any) -> None:
        bundle = AssetBundle(self.owner, str(STATIC / "g"), ("all.js",), "app")
        api.points.contribute("core.assets", bundle)
        api.points.contribute("core.settings", SettingsSchema(self.owner, "server", SCHEMA))


CONTRIBUTOR = Extension()
