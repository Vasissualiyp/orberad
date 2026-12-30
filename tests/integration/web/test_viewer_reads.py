"""A viewer device reads every GET route, page and stream frame of a real server, and none holds
what stands in the owner's config file: paths, commands and addresses."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentctl_core import builtin
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import fakessh, plugins
from agentctl_core.testing.tmux import wait_for
from agentctl_core.testing.web import ServerProcess, pair

SECRET = "canary"  # in every value that a viewer may not see
BODY = """
from agentctl_core.kernel.contrib import SettingsSchema

HIDDEN = {"type": "string", "x-file-only": True, "default": "/opt/canary-default"}
BOX = {"type": "object", "properties": {"path": HIDDEN, "label": {"type": "string"}}}
OUTER = {**BOX, "default": {"path": "/opt/canary-outer"}}
ROWS = {"type": "array", "items": BOX}
SCHEMA = {"type": "object", "properties": {"tool": HIDDEN, "box": OUTER, "rows": ROWS}}


class Plugin:
    id = owner = "sample"

    def register(self, api):
        api.points.contribute("core.settings", SettingsSchema("sample", "server", SCHEMA))
"""
BROKEN = """
class Plugin:
    id = owner = "broken"

    def register(self, api):
        raise RuntimeError("cannot run /opt/canary-broken")
"""
CONFIG = """
[[hosts]]
name = "box2"
ssh = "canary.example.com"
[[hosts]]
name = "box3"
ssh = "canary3.example.com"
node = ["/opt/canary-node"]
[web]
public_url = "http://localhost:8790"
[agents]
worktree_root = "/opt/canary-trees"
[harness.claude]
command = ["/opt/canary-claude", "--canary"]
[harness.canary]
x = "canary"
[plugins.sample]
tool = "/opt/canary-tool"
unknown = "canary-unknown"
box = { path = "/opt/canary-box", label = "one", other = "canary-other" }
rows = [{ path = "/opt/canary-row", label = "two", other = "canary-other" }]
"""


@pytest.fixture
def home(real_tmux_bin, tmp_path: Path, monkeypatch) -> Path:
    body = {"sample": BODY, "broken": BROKEN}
    trees = [plugins.make_tree(tmp_path / f"canary-{i}", i, body=b) for i, b in body.items()]
    home = plugins.home_with(trees, tmp_path / "actl")
    (home / "config" / "config.toml").write_text(CONFIG)
    fakessh.install(tmp_path, monkeypatch, {})  # it knows no machine, and says which it was asked
    return home


def get_routes() -> list[str]:
    paths, settings = Paths.from_env(), Config()  # core's own: the sample plugin stays out of here
    found = boot(builtin.contributors(config=settings, env={}), paths=paths, config=settings,
                 surface="web")  # fmt: skip
    found.bus.close()
    return [r.path for r in found.points.items("core.routes") if r.method == "GET"]


def test_a_viewer_reads_nothing_of_the_config_file(home: Path, tmp_path: Path) -> None:
    routes = get_routes()
    with ServerProcess(env={"ACTL_HOME": str(home)}) as server:
        owner = pair(server.url, server.pair_link)
        link = owner.post("/api/pair", {"via": "click", "viewer": True}).json()["link"]
        viewer = pair(server.url, link)
        made = owner.post("/api/new", {"kind": "fake", "cwd": str(tmp_path), "via": "click"})
        assert made.status == 200, made.body
        ref = made.json()["card"]["ref"]

        def said() -> bool:
            return SECRET in json.dumps(owner.get("/api/hosts").json())

        wait_for(said, timeout=20)  # ssh has failed, and named the address
        values = {"{path...}": "agents", "{ref}": ref, "{id}": "sample", "{name}": "a.md"}
        values |= {"{owner}": "sample", "{build}": "0", "{provider}": "passkey", "{job}": "j-0"}
        seen = {}
        for route in routes:
            path = route
            for name, value in values.items():
                path = path.replace(name, value)
            if path == "/api/events" or path.startswith("/static"):
                continue
            answer = viewer.get(path)
            seen[path] = f"{answer.headers}\n{answer.body.decode(errors='replace')}"
        for path in ("/api/plugins/broken", "/api/fleet?all=1", "/api/agents/box2/fake-1",
                     "/api/agents/box3/fake-1/transcript", "/api/search?q=canary-tool",
                     "/api/history?kinds=host.down", "/app/plugins", "/app/hosts"):  # fmt: skip
            seen[path] = viewer.get(path).body.decode(errors="replace")
        for query in ("", "?all=1"):
            stream = viewer.stream(f"/api/events{query}")
            frame = ""
            while "event: fleet" not in frame or not frame.endswith("\n\n"):
                frame += stream.readline().decode()
            stream.connection.close()
            seen[f"/api/events{query}"] = frame
        # the directory of the trees is this test's own name for them, seen in the agent's cwd only
        leaks = {path: text[max(0, text.find(SECRET) - 80):][:200] for path, text in seen.items()
                 if SECRET in text and path != "/api/search?q=canary-tool"}  # fmt: skip
        assert not leaks
        assert len(seen) > 25 and '"box2"' in seen["/api/hosts"]

        shown = json.dumps(
            [owner.get("/api/settings").json(), owner.get("/api/settings/schema").json()]
        )
        for name in ("tool", "box", "row", "default", "outer"):
            assert f"/opt/canary-{name}" in shown, name
        box = owner.get("/api/settings").json()["values"]["sample"]["box"]
        del box["other"]  # the page sends what the schema names
        sent = {"owner": "sample", "values": {"box": {**box, "label": "new"}}}
        assert owner.post("/api/settings", sent).status == 200
        evil = {"owner": "sample", "values": {"box": {**box, "path": "/tmp/x"}}}
        assert owner.post("/api/settings", evil).status == 400
        held = owner.get("/api/settings").json()["values"]["sample"]["box"]
        assert (held["label"], held["path"]) == ("new", "/opt/canary-box")
