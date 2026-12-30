"""The app can be installed: its manifest, its icons and what the page says to the system."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from agentctl_core.web.pages import STATIC
from agentctl_core.web.routes import notify


@pytest.mark.parametrize(
    ("name", "size"),
    [("app-192", 192), ("app-512", 512), ("app-512-maskable", 512), ("apple-touch-icon", 180)],
)
def test_the_icons_have_their_sizes(name: str, size: int) -> None:
    head = (STATIC / "icons" / f"{name}.png").read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", head[16:24]) == (size, size)


def test_the_manifest_names_files_that_exist() -> None:
    class Assets:
        def url(self, path: str) -> str:
            return f"/static/b/x/{path}"

    class Request:
        class app:
            assets = Assets()

    answer = notify.manifest(Request())  # type: ignore[arg-type]
    assert answer.content_type == "application/manifest+json"
    body = json.loads(answer.body)
    assert body["start_url"].startswith(body["scope"])
    assert {icon["purpose"] for icon in body["icons"]} == {"any", "maskable"}
    for icon in body["icons"]:
        assert (Path(STATIC) / icon["src"].removeprefix("/static/b/x/")).is_file()
