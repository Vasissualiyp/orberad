"""What builtin gives the plugin service of the real server: the restart and the other machines;
and that the fixture server has a service of its own."""

from __future__ import annotations

import os

import pytest

from agentctl_core import builtin
from agentctl_core.hosts import inventory, node
from agentctl_core.kernel import config as configs
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.paths import Paths
from agentctl_core.web import restart
from agentctl_core.web.fixture.plugins import FixtureManager


def real_manager():
    return builtin._manager(Paths.from_env(), configs.Config({}), set)


def test_restart_is_the_web_servers_own(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Paths] = []
    monkeypatch.setattr(restart, "from_web", asked.append)
    real_manager()._restart()
    assert [p.state_dir for p in asked] == [Paths.from_env().state_dir]


def test_only_the_node_machines_are_asked_for_their_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listed = [
        inventory.HostConf("box1", local=True),
        inventory.HostConf("box2"),
        inventory.HostConf("box3", mode="agentless"),
        inventory.HostConf("box4", mode="off"),
    ]
    monkeypatch.setattr(inventory, "hosts", lambda: tuple(listed))
    calls: list[tuple] = []
    monkeypatch.setattr(node, "call", lambda *args: calls.append(args) or {"plugins": []})
    found = real_manager()
    assert found._node_hosts() == ["box2"]
    assert found._ask_host("box2") == {"plugins": []}
    assert calls == [("box2", "plugin.list", {})]


def test_the_fixture_server_has_the_made_up_service() -> None:
    paths = Paths.from_env()
    paths.ensure()
    config = configs.load(paths)
    found = builtin.contributors(
        config=config, env=dict(os.environ), backend="fixture", surface="web"
    )
    server = boot(found, paths=paths, config=config, surface="web")
    try:
        service = server.services.require("core.plugins", ">=1,<2")
        assert isinstance(service, FixtureManager)
        routes = {r.path for r in server.points.items("core.routes")}
        assert {"/api/x/fixture/plugins-safe", "/api/x/fixture/plugins-job"} <= routes
        assert service.backend.features()["plugins"] is True
    finally:
        server.bus.close()
