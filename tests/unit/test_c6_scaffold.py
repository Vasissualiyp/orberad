"""The declarations behind the timeline, notifications and workspaces."""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import builtin, timeline, workspaces
from agentctl_core.hosts import ops
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.config import Config, View
from agentctl_core.kernel.contrib import NotifyChannel
from agentctl_core.kernel.corepoints import define_core_points
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.points import Points
from agentctl_core.kernel.services import Services
from agentctl_core.model.types import Actor, Event, Fleet, Page
from agentctl_core.timeline import remote
from agentctl_core.web.backend import Backend
from agentctl_core.web.fixture import FixtureBackend, past
from agentctl_core.web.realbackend import AgentsBackend
from agentctl_core.web.sse import Hub
from agentctl_core.workspaces import hub as workspaces_hub

NEW = ("timeline_lanes", "workspace_delete", "workspace_order")
TESTS = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("cls", [Backend, AgentsBackend, FixtureBackend])
@pytest.mark.parametrize("name", NEW)
def test_the_backends_have_the_new_methods(cls: type, name: str) -> None:
    wanted = list(inspect.signature(getattr(Backend, name)).parameters)
    assert list(inspect.signature(getattr(cls, name)).parameters) == wanted


def test_the_real_backend_passes_on(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list = []
    for module, name in (
        (remote, "page"),
        (remote, "lanes"),
        *((workspaces_hub, n) for n in ("view", "save", "delete", "order")),
    ):
        monkeypatch.setattr(module, name, lambda *a, _n=name: seen.append((_n, a)) or [])
    backend = AgentsBackend(Bus())
    actor = Actor("web")
    backend.timeline("host:box1", "a", "b", None, 5, cursor="c")
    backend.timeline_lanes(None, "a", "b", 60)
    assert backend.workspaces() == ()
    backend.workspace_save("w", "n", {}, 1, actor)
    backend.workspace_delete("w", 1, actor)
    assert backend.workspace_order(["w"], actor) == ()
    assert seen == [
        ("page", ("host:box1", ("a", "b"), None, 5, "c")),
        ("lanes", (None, ("a", "b"), 60)),
        ("view", ()),
        ("save", ("w", "n", {}, 1, actor)),
        ("delete", ("w", 1, actor)),
        ("order", (["w"], actor)),
    ]


def test_the_packages_name_functions() -> None:
    # importing the module of the same name must not replace the function
    importlib.import_module("agentctl_core.timeline.lanes")
    assert timeline.lanes is remote.lanes and timeline.query is remote.query
    assert workspaces.list is workspaces_hub.view and workspaces.save is workspaces_hub.save


def test_declared_fields_and_ops() -> None:
    assert Page(()).stale == ()
    fields = {f.name: f.default for f in dataclasses.fields(NotifyChannel)}
    assert fields["per_device"] is False
    assert "journal" not in ops.LATER and "grep" in ops.LATER


@pytest.mark.parametrize("backend", ["real", "fixture"])
def test_the_sample_plugin_boots_with_the_built_ins(
    monkeypatch: pytest.MonkeyPatch, backend: str
) -> None:
    monkeypatch.syspath_prepend(str(TESTS))
    config = Config(None)
    entries = {"ACTL_CONTRIB": "sample_ext.c:CONTRIBUTOR"}
    found = boot(
        builtin.contributors(config=config, env=entries, backend=backend),
        paths=Paths.from_env(),
        config=config,
    )
    report = {entry.id: entry.status for entry in found.report}
    new = ("sample-c", "core.timeline", "core.notify", "core.notify-web", "core.workspaces")
    assert {report[name] for name in new} == {"ok"}
    assert {"journal", "workspaces.view", "workspaces.write"} <= {
        item.op for item in found.points.items("core.node_ops")
    }
    found.bus.close()


def _hub() -> tuple[Hub, Bus]:
    points = Points()
    define_core_points(points)
    silent = SimpleNamespace(
        epoch="abc123",
        subscribe=lambda fn: lambda: None,
        fleet=lambda all=False: Fleet((), rev=1, epoch="abc123"),
        now=lambda: 0.0,
    )
    app = SimpleNamespace(
        backend=silent,
        bus=Bus(),
        points=points,
        services=Services(),
        config=View({}),
        version="1",
        build="0",
    )
    return Hub(app), app.bus


def test_a_frame_for_devices_reaches_and_replays_to_those_only() -> None:
    async def main() -> None:
        hub, bus = _hub()
        streams = {name: hub.reserve(name) for name in ("d1", "d2")}
        for stream in streams.values():
            hub.open(stream, [])
        got: dict[str, list[str]] = {name: [] for name in streams}
        for name, stream in streams.items():
            stream.push = got[name].append
        hub.publish("notify", {"id": "n-1"}, devices=frozenset({"d1"}))
        bus.publish(Event("notify.raised", {"note": {"id": "n-2"}, "to": ["d1"]}))
        bus.publish(Event("workspace.changed", {"id": "w", "rev": 3, "op": "delete"}))
        bus.drain()
        for name, has in (("d1", True), ("d2", False)):
            text = "".join(got[name])
            assert ("n-1" in text, "n-2" in text) == (has, has)
            assert 'data: {"id":"w","rev":3,"deleted":true}' in text
            again = "".join(hub.open(hub.reserve(name), [], last_id="abc123.0"))
            assert ("n-1" in again, "n-2" in again, "workspace" in again) == (has, has, True)
        hub.shutdown()
        bus.close()

    asyncio.run(main())


def test_the_fixture_hands_its_events_to_the_lane_builder(monkeypatch: pytest.MonkeyPatch) -> None:
    def build(states, before, marks, **window):
        lanes = [{"ref": ref, "segs": [], "marks": []} for ref in {row[1] for row in states}]
        return {"lanes": lanes, "states": states, "marks": marks, "before": before, **window}

    monkeypatch.setattr(past, "build", build)
    backend = FixtureBackend()
    found = backend.timeline_lanes(None, "", "", 60)
    assert found["end"] - found["start"] == 86400 and found["res"] == 60
    assert found["states"] == sorted(found["states"]) and found["states"]
    assert all(found["start"] <= row[0] < found["end"] for row in found["states"] + found["marks"])
    assert all("group" in lane for lane in found["lanes"])
    # only the two removed agents of the made-up history have no card
    assert all(lane["gone"] == ("-gone" in lane["ref"]) for lane in found["lanes"])
    ref = next(row[1] for row in found["states"] if "-gone" not in row[1])
    assert {row[1] for row in backend.timeline_lanes(ref, "", "", None)["states"]} == {ref}
