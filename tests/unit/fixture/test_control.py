"""The contributor and its control routes."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Event
from agentctl_core.testing import plugins, web
from agentctl_core.web.fixture import CONTROL, Fixture, agent_refs, control
from agentctl_core.web.http import HttpError

REFS = agent_refs()


def booted(fixture: Fixture) -> Any:
    paths = Paths.from_env()
    paths.ensure()
    return boot([CorePoints(), fixture], paths=paths, config=config.Config({}), surface="web")


def test_the_contributor_provides_the_backend_and_the_routes() -> None:
    fixture = Fixture()
    result = booted(fixture)
    try:
        assert [e.status for e in result.report] == ["ok", "ok"]
        assert result.services.require("core.backend", ">=1,<2") is fixture.backend
        routes = {f"{r.method} {r.path}": r for r in result.points.items("core.routes")}
        assert set(routes) == {f"{m} /api/x/fixture/{p}" for m, p, _ in CONTROL}
        assert all(r.policy.role == "owner" and r.policy.csrf for r in routes.values())
        assert {s.owner for s in result.points.items("core.settings")} == {"fixture", "forecast"}
        assert {f.id for f in result.points.items("core.card_fields")} == {"fixture"}
        assert [e.name for e in result.points.items("core.sse_events")] == ["fixture.filler"]
        got: list = []
        result.bus.subscribe("agent.*", got.append)
        fixture.backend.step(6)
        assert result.bus.drain() and got
    finally:
        result.bus.close()


@pytest.mark.parametrize("args", [("never",), (0, "manual", 0.0), (0, "manual", -1.0)])
def test_the_contributor_refuses_bad_arguments(args: tuple) -> None:
    with pytest.raises(ValueError):
        Fixture(0, *args) if len(args) == 1 else Fixture(*args)


def request(backend: Any, body: Any = None, hub: Any = None) -> Any:
    return SimpleNamespace(json=body, app=SimpleNamespace(backend=backend, hub=hub))


def test_handlers() -> None:
    backend = Fixture().backend
    stepped = control.step(request(backend, {"seconds": 6, "steps": 1}))
    assert stepped["now"] >= 1_900_000_006 and stepped["applied"][0] == "stream.1"
    state = control.state(request(backend))
    assert state["seed"] == 0 and state["pending"] > 0
    armed = control.fault(request(backend, {"method": "act", "error": "500"}))
    assert armed == {"armed": {"method": "act", "error": "500", "count": 1}}
    assert control.reset(request(backend, {"seed": -1}))["now"]
    assert backend.seed == -1
    control.reset(request(backend, {}))
    assert backend.seed == -1
    assert control.drop_streams(request(backend)) == {"dropped": 0}
    hub = SimpleNamespace(drop_all=lambda: 2)
    assert control.drop_streams(request(backend, {}, hub)) == {"dropped": 2}


@pytest.mark.parametrize(
    ("handler", "body"),
    [
        (control.step, None),
        (control.step, {"seconds": -1}),
        (control.step, {"seconds": "1"}),
        (control.step, {"seconds": float("nan")}),
        (control.step, {"steps": 1.5}),
        (control.step, {"steps": 10_001}),
        (control.reset, {"seed": -2}),
        (control.reset, {"seed": "1"}),
        (control.fault, {"method": "act"}),
        (control.message, {"from": "box1/claude-fx01"}),
        (control.message, {"from": 1, "to": "box1/claude-fx01"}),
    ],
)
def test_handlers_refuse_bad_bodies(handler: Any, body: Any) -> None:
    with pytest.raises(HttpError) as caught:
        handler(request(Fixture().backend, body))
    assert caught.value.status == 400


def test_over_http() -> None:
    drops: list[int] = []
    hub = SimpleNamespace(drop_all=lambda: drops.append(1) or 3, shutdown=lambda: None)
    fixture = Fixture()
    with web.InProcessServer([fixture], backend=web.StubBackend(), hub=lambda _: hub) as server:
        owner = server.session()
        stepped = owner.post("/api/x/fixture/step", {"seconds": 60})
        assert stepped.status == 200 and len(stepped.json()["applied"]) == 10
        assert owner.get("/api/x/fixture/state").json()["pending"] == 0
        assert owner.post("/api/x/fixture/reset", {"seed": -1}).status == 200
        fault = owner.post("/api/x/fixture/fault", {"method": "act", "error": "stale"})
        assert fault.status == 200
        assert owner.post("/api/x/fixture/fault", {"method": "no", "error": "500"}).status == 400
        assert owner.post("/api/x/fixture/streams/drop").json() == {"dropped": 3} and drops
        pair = {"from": REFS["stream"], "to": REFS["parent"]}
        assert owner.post("/api/x/fixture/reset", {"seed": 0}).status == 200
        said = owner.post("/api/x/fixture/message", pair)
        assert said.status == 200 and sorted(said.json()) == ["now", "ts"]
        viewer = server.session(role="viewer")
        assert viewer.post("/api/x/fixture/message", pair).status == 403
        assert viewer.post("/api/x/fixture/message", pair).status == 403
        assert viewer.post("/api/x/fixture/step", {}).status == 403
        no_token = owner.raw(
            "POST",
            "/api/x/fixture/step",
            b"{}",
            {"origin": owner.origin, "cookie": owner.cookie, "content-type": "application/json"},
        )
        assert no_token.status == 403
        assert web.HttpSession(server.url).post("/api/x/fixture/step", {}).status == 401


def test_a_card_field_is_computed_again_on_its_refresh_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = """
from agentctl_core.kernel.contrib import CardField


class Plugin:
    id = owner = "demo"

    def register(self, api):
        said = {"n": 1}
        api.services.provide("demo.said", said, version="1.0")
        api.services.provide("demo.api", api, version="1.0")
        field = CardField("demo.n", lambda rec: dict(said), refresh="demo.changed")
        api.points.contribute("core.card_fields", field)
"""
    tree = plugins.make_tree(tmp_path / "t", "demo", body=body)
    monkeypatch.setattr(sys, "path", list(sys.path))
    booted = plugins.boot_with(tree)
    for name in [n for n in sys.modules if n.startswith("actl_demo")]:
        del sys.modules[name]
    backend = booted.services.require("core.backend")
    heard = threading.Event()
    backend.subscribe(lambda event: event.name == "agent.cards" and heard.set())
    assert backend.fleet().cards[0].x["demo.n"] == {"n": 1}
    booted.services.require("demo.said")["n"] = 2
    booted.services.require("demo.api").bus.publish(Event("demo.changed", {}))
    assert heard.wait(10)
    assert backend.fleet().cards[0].x["demo.n"] == {"n": 2}
