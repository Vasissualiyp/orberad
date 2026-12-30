"""`api.audit`: a plugin's own line of the audit log, and `Policy.audit_target` for its routes."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agentctl_core import builtin
from agentctl_core.agents import rails
from agentctl_core.auth.audit import Audit
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

BODY = """
from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.web.http import Response


class Plugin:
    id = owner = "demo"

    def register(self, api):
        api.services.provide("demo.api", api, version="1.0")
        policy = Policy(audit="demo.switch", audit_target="name")
        handler = lambda request: Response.json({})
        api.points.contribute("core.routes", Route("POST", "/api/x/demo/{name}", handler, policy))
"""


@pytest.fixture(autouse=True)
def forgotten(monkeypatch: pytest.MonkeyPatch):
    """What a boot of this process imported is dropped again."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield
    for name in [n for n in sys.modules if n.startswith("actl_")]:
        del sys.modules[name]


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return plugins.make_tree(tmp_path / "t", "demo", body=BODY)


def lines(paths: Paths) -> list[dict]:
    return Audit(paths).tail()


@pytest.mark.parametrize(("agent", "surface"), [(None, "cli"), ("box1/claude-a", "agent")])
def test_a_command_line_writes_who_runs_it(tree, monkeypatch, agent, surface) -> None:
    monkeypatch.setattr(rails, "inside_agent", lambda *a, **k: agent)
    booted = plugins.boot_with(tree)
    booted.services.require("demo.api").audit("disable", target="nightly", outcome="denied")
    (line,) = lines(booted.paths)
    assert (line["action"], line["surface"], line["target"]) == (
        "x.demo.disable",
        surface,
        "nightly",
    )
    assert line["result"] == "denied" and line["device"] is None


def test_a_server_writes_the_plugin_and_nothing_a_plugin_says_about_itself(
    tree, monkeypatch
) -> None:
    home = plugins.home_with(tree)
    plugins._forget([tree])
    monkeypatch.setenv("ACTL_HOME", str(home))
    settings = config.load(Paths.from_env())
    found = builtin.contributors(config=settings, env={}, backend="fixture", surface="web")
    booted = boot(found, paths=Paths.from_env(), config=settings, surface="web")
    api = booted.services.require("demo.api")
    api.audit("agent.kill", target="a\n" + "{}")
    (line,) = lines(booted.paths)
    assert line["action"] == "x.demo.agent.kill" and line["surface"] == "plugin:demo"
    for bad in ("", "x\ny", "A", "../a", "a" * 61):
        with pytest.raises(ValueError):
            api.audit(bad)
    with pytest.raises(ValueError):
        api.audit("a", outcome="yes")
    assert len(lines(booted.paths)) == 1


def test_a_route_names_the_path_parameter_of_its_target(tree, tmp_path: Path) -> None:
    home = tmp_path / "served"
    with plugins.fixture_server(tree, home=home) as server:
        assert server.session.post("/api/x/demo/nightly", {}).status == 200
        written = lines(Paths.from_env({"ACTL_HOME": str(home)}))
    found = next(line for line in written if line["action"] == "demo.switch")
    assert found["target"] == "nightly"
