"""Linked chats on the Devices page, wide and narrow, light and dark."""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.sync_api import expect

from agentctl_core.auth.links import LinkStore
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

from .conftest import App, get
from .test_devices import SIZES, look
from .test_login import host_paths, localhost

CHANNEL = "sample-chat.owner"
MANIFEST = """manifest = 1
id = "sample-chat"
name = "Sample chat"
version = "0.1.0"
description = "A person channel, for the Devices page."
license = "AGPL-3.0-or-later"

[requires]
core = ">=1.16,<2"

[entry]
python = "actl_sample_chat:contributor"
"""
PLUGIN = """from agentctl_core.kernel.contrib import PersonChannel


class Plugin:
    id = owner = "sample-chat"

    def register(self, api):
        api.points.contribute(
            "core.person_channels", PersonChannel("sample-chat.owner", "Sample chat")
        )


def contributor():
    return Plugin()
"""


@pytest.fixture
def app_env(tmp_path: Path) -> dict[str, str]:
    tree = tmp_path / "sample-chat"
    package = tree / "src" / "actl_sample_chat"
    package.mkdir(parents=True)
    (tree / "plugin.toml").write_text(MANIFEST)
    (package / "__init__.py").write_text(PLUGIN)
    home = plugins.home_with(tree, tmp_path / "actl")
    paths = Paths.from_env({"ACTL_HOME": str(home)})
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(f'[agents]\nanswer_from = ["{CHANNEL}"]\n')
    return {}


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(("size", "smallest"), SIZES, ids=["desktop", "phone"])
def test_a_linked_chat_is_named_and_signed_out(
    app: App, tmp_path: Path, size, smallest: int, theme: str
) -> None:
    link = localhost(app.server.pair_link)
    with app.page(size=size, theme=theme, link=link) as (page, _):
        own = get(page, "/api/session")["device"]["id"]
        sessions = LinkStore(host_paths(app))
        sessions.link(CHANNEL, "chat-alice", name="Alice's chat", answers=True, by=own)
        sessions.link(CHANNEL, "chat-read", name="reading chat", answers=False, by=None)
        page.goto(localhost(app.url) + "app/devices")

        row = page.locator(".devices-card .row").filter(has_text="Alice's chat")
        expect(row).to_contain_text("Sample chat · last seen")
        expect(row.get_by_text("answer prompts")).to_have_count(1)
        expect(row.get_by_text("Chat", exact=True)).to_be_visible()
        expect(row.get_by_text("Can answer prompts", exact=True)).to_be_visible()
        other = page.locator(".devices-card .row").filter(has_text="reading chat")
        expect(other).to_contain_text("Reads and writes; cannot answer prompts")
        look(page, smallest, tmp_path / "chats.png")

        row.get_by_role("button", name="Sign out").click()
        asks = page.locator("dialog")
        expect(asks).to_contain_text(
            "The chat is unlinked at once. It needs a new code to come back."
        )
        page.screenshot(path=tmp_path / "chats-signout.png")
        asks.get_by_role("button", name="Sign out").click()
        expect(row.filter(has=page.get_by_role("button", name="Sign out"))).to_have_count(0)
        expect(page.locator(".ended summary")).to_contain_text("Recently signed out (1)")
    assert [d.name for d in sessions.devices() if d.method.startswith("channel:")] == [
        "reading chat"
    ]
