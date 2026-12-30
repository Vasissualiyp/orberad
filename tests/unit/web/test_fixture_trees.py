"""The fixture server shows the trees of `[plugins] paths`, and keeps to a plugin's own
`x-file-only`: what a plugin's author sees of their own plugin on it."""

from __future__ import annotations

from typing import Any

import pytest

from agentctl_core.testing import plugins

SAMPLE = """from agentctl_core.kernel.contrib import SettingsSchema

SCHEMA = {
    "type": "object",
    "properties": {
        "server": {"type": "string", "x-file-only": True},
        "words": {"type": "string"},
    },
}


class Plugin:
    id = owner = "sample"

    def register(self, api):
        api.points.contribute("core.settings", SettingsSchema("sample", "server", SCHEMA))
"""

FAILS = """class Plugin:
    id = owner = "hurt"

    def register(self, api):
        raise ValueError("made to fail")
"""


@pytest.fixture(scope="module")
def server(tmp_path_factory) -> Any:
    root = tmp_path_factory.mktemp("trees")
    trees = [
        plugins.make_tree(root / "sample", "sample", body=SAMPLE),
        plugins.make_tree(root / "hurt", "hurt", body=FAILS),
    ]
    with plugins.fixture_server(trees) as running:
        yield running


def rows(server) -> dict[str, dict]:
    answer = server.session.get("/api/plugins")
    assert answer.status == 200, answer.body
    return {row["id"]: row for row in answer.json()["plugins"]}


def test_the_trees_are_listed_with_their_real_state(server):
    found = rows(server)
    assert "forecast" in found, "the made-up plugins stay"
    sample = found["sample"]
    assert (sample["state"], sample["enabled"]) == ("ok", True)
    assert sample["source"]["kind"] == "config", "as the real server says"
    assert sample["source"]["path"].endswith("/sample")
    assert sample["has_settings"] is True
    assert sample["version"] == "0.1.0"
    hurt = found["hurt"]
    assert hurt["state"] == "failed"
    assert "made to fail" in hurt["reason"]
    assert hurt["has_settings"] is False


def test_one_tree_is_told_with_its_manifest(server):
    answer = server.session.get("/api/plugins/sample")
    assert answer.status == 200, answer.body
    assert answer.json()["manifest"]["id"] == "sample"


@pytest.mark.parametrize("action", ["enable", "disable", "remove", "check-update"])
def test_a_tree_is_only_shown(server, action):
    answer = server.session.post(f"/api/plugins/sample/{action}", {"via": "click"})
    assert answer.status == 400, answer.body
    assert "the fixture server only shows it" in answer.json()["error"]
    assert rows(server)["sample"]["enabled"] is True


def test_what_the_plugin_marked_is_not_saved(server):
    def save(values: dict) -> Any:
        return server.session.post("/api/settings", {"owner": "sample", "values": values})

    schemas = server.session.get("/api/settings/schema").json()["schemas"]
    (own,) = [s for s in schemas if s["owner"] == "sample"]
    assert own["schema"]["properties"]["server"]["x-file-only"] is True
    refused = save({"server": "https://example.com", "words": "a"})
    assert refused.status == 400, refused.body
    assert "can only be changed in the config file" in refused.json()["error"]
    assert "sample" not in server.session.get("/api/settings").json()["values"]
    assert save({"words": "a"}).status == 200
