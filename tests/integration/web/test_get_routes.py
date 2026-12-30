"""Every GET route of a server over the fixture: reading changes nothing, and a viewer reads
all but what only the owner may see."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from agentctl_core import builtin
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.web import ServerProcess, pair
from agentctl_core.web.fixture import agent_refs

OWNER_ONLY = {
    "/api/channels",
    "/api/devices",
    "/api/login",
    "/api/new/choices",
    "/api/new/complete",
    "/api/x/fixture/state",
    "/api/sessions",
    "/api/agents/{ref}/handoff",
    "/api/plugins/jobs/{job}",
}
VALUES = {
    "{path...}": "agents",
    "{build}": "0123456789",
    "{name}": "report.md",
    "{owner}": "forecast",
    "{provider}": "passkey",
    "{id}": "forecast",
    "{job}": "j-00000000",
}
# Declared, not built yet: they answer 501. Take a path out when its handler exists.
PLANNED: set[str] = set()
QUERY = {
    "/api/new/complete": "?path=~/",
    "/api/models": "?kind=claude",
    "/api/search": "?q=tests",
    "/api/agents/{ref}/tool": "?ref=tool-4",
    "/api/history/turn": f"?ref={agent_refs()['stream']}&ts=2030-03-17T17:46:40Z",
}


def get_routes() -> list[str]:
    config = Config()
    found = boot(
        builtin.contributors(config=config, env={}, backend="fixture"),
        paths=Paths.from_env(),
        config=config,
        surface="web",
    )
    found.bus.close()
    return [r.path for r in found.points.items("core.routes") if r.method == "GET"]


def address(path: str) -> str:
    refs = agent_refs()
    wanted = "unseen" if "outbox" in path else "stream"
    found = path.replace("{ref}", refs[wanted])
    for name, value in VALUES.items():
        found = found.replace(name, value)
    assert "{" not in found, f"say what to ask {path} for"
    return found + QUERY.get(path, "")


@pytest.fixture
def server() -> Iterator[ServerProcess]:
    with ServerProcess("--fixture", "--clock", "manual") as running:
        yield running


def ask(session: Any, path: str) -> int:
    if path != "/api/events":
        return session.get(address(path)).status
    stream = session.stream(address(path))
    try:
        return stream.status
    finally:
        stream.connection.close()


def test_reading_changes_nothing_and_a_viewer_reads(server: ServerProcess) -> None:
    owner = pair(server.url, server.pair_link)
    link = owner.post("/api/pair", {"via": "click", "viewer": True}).json()["link"]
    viewer = pair(server.url, link)
    paths = get_routes()
    assert set(paths) > OWNER_ONLY and len(paths) > 20

    def state() -> dict[str, Any]:
        fleet = owner.get("/api/fleet?all=1").json()
        groups = owner.get("/api/groups").json()
        settings = owner.get("/api/settings").json()
        devices = [d["id"] for d in owner.get("/api/devices").json()["devices"]]
        return {
            "fleet": (fleet["rev"], fleet["cards"]),
            "groups": (groups["rev"], groups["projects_rev"], groups["layout_rev"]),
            "settings": settings["rev"],
            "devices": devices,
        }

    before = state()
    for path in paths:
        fine = (501,) if path in PLANNED else (200, 302)
        if path.startswith("/static/") or "{job}" in path:  # no job was started
            fine += (404,)
        assert ask(owner, path) in fine, path
        assert ask(viewer, path) == (403 if path in OWNER_ONLY else ask(owner, path)), path
    assert state() == before
