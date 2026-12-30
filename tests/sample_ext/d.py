"""`sample-d`: what a plugin adds around the message box, a page of its own, a start source and
an icon of its own."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentctl_core.kernel.contrib import AssetBundle, Policy, Route, StartSource

STATIC = Path(__file__).resolve().parent / "static"


def _options(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    where = ctx.get("group") or "no group"
    fill = {"cwd": "~/src/docs", "prompt": "Write the release notes.", "worktree": "notes"}
    return [
        {"id": "notes", "label": "Release notes", "detail": f"for {where}", "fill": fill},
        {"id": "off", "label": "Old draft", "disabled": "its folder is gone", "fill": fill},
    ]


class Extension:
    id = "sample-d"
    owner = "sample-d"

    def register(self, api: Any) -> None:
        def own_page(request: Any) -> Any:
            from agentctl_core.web import pages

            return pages.document(request, "sample-d.page", "Sample page")

        api.points.contribute(
            "core.routes", Route("GET", "/x/sample-d/", own_page, Policy(role="viewer"))
        )
        app = AssetBundle(self.owner, str(STATIC / "d"), ("slots.js",), "app")
        page = AssetBundle(self.owner, str(STATIC / "dpage"), ("page.js",), "sample-d.page")
        for bundle in (app, page):
            api.points.contribute("core.assets", bundle)
        api.points.contribute("core.start_sources", StartSource("sample-d", "Templates", _options))


CONTRIBUTOR = Extension()
