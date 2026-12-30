"""The hub and a machine that is not: the cache, forwarded writes and the watcher."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import node
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.model.types import Actor
from agentctl_core.testing.agents import make_context
from agentctl_core.workspaces import hub

PERSON = Actor("web", human=True, via="click", device="d1")
VIEWER = replace(PERSON, role="viewer")
ROOT = {"type": "panel", "id": "p-panel001", "panel": "chat", "state": {"ref": None}}


class Machines:
    """This machine is box1, the hub box2: each with a home of its own, switched by the
    environment; node.call runs the real node ops on box2."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: FakeClock):
        self.monkeypatch, self.up, self.calls, self.status = monkeypatch, True, [], "timeout"
        self.homes = {}
        self.contexts = {}
        for name in ("box1", "box2"):
            directory = tmp_path / name
            config = directory / "actl" / "config"
            config.mkdir(parents=True)
            (config / "config.toml").write_text('[fleet]\nhub = "box2"\n')
            self.homes[name] = directory / "actl"
            self.contexts[name] = replace(make_context(directory, clock=clock), host=name)

    def use(self, name: str) -> None:
        self.monkeypatch.setenv("ACTL_HOME", str(self.homes[name]))
        records.use(self.contexts[name])

    def call(self, host: str, op: str, payload: dict, timeout: float = 20.0) -> dict:
        assert host == "box2"
        self.calls.append((op, payload, timeout))
        if not self.up:
            raise Refused("host_down", "box2 does not answer", host=host, status=self.status)
        self.use("box2")
        try:
            handler = {"workspaces.view": hub.node_view, "workspaces.write": hub.node_write}[op]
            sent = json.loads(json.dumps(payload)) | {"from": "box1"}
            return json.loads(json.dumps(handler(sent)))
        finally:
            self.use("box1")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    found = FakeClock()
    monkeypatch.setattr(hub, "clock", found)
    monkeypatch.setattr(hub, "_seen", None)
    monkeypatch.setattr(hub, "_stale", False)
    monkeypatch.setattr(hub, "PANEL_CHECKS", {})
    monkeypatch.setattr(hub, "publisher", None)
    return found


@pytest.fixture
def events(clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> list:
    found: list = []
    monkeypatch.setattr(hub, "publisher", lambda e: found.append((e.name, e.data)))
    return found


@pytest.fixture
def machines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: FakeClock):
    found = Machines(tmp_path, monkeypatch, clock)
    restore = records.use(found.contexts["box1"])
    found.use("box1")
    monkeypatch.setattr(node, "call", found.call)
    yield found
    restore()


def on_hub(machines: Machines, fn, *args):
    machines.use("box2")
    try:
        return fn(*args)
    finally:
        machines.use("box1")


def test_on_the_hub_the_store_is_used(machines: Machines, events: list) -> None:
    machines.use("box2")
    saved = hub.save("w", "W", ROOT, None, PERSON)
    assert hub.view() == [saved] and not hub.stale()
    assert [w.id for w in hub.order(["w"], PERSON)] == ["w"]
    hub.delete("w", 1, PERSON)
    assert hub.view() == [] and machines.calls == []
    hub.watch()
    assert events == []  # its own journal tells its server
    with pytest.raises(Refused, match="viewer"):
        hub.delete("w", None, VIEWER)


def test_the_hubs_checks_run(machines: Machines) -> None:
    def refuse(state: dict) -> dict:
        raise ValueError("no")

    hub.PANEL_CHECKS["chat"] = refuse
    with pytest.raises(Refused, match="panel p-panel001: no"):
        hub.save("w", "W", ROOT, None, PERSON)
    assert machines.calls == []  # refused before the hub is asked


def test_writes_go_to_the_hub_and_refresh_the_cache(machines: Machines, events: list) -> None:
    saved = hub.save("w", "W", ROOT, 0, PERSON)
    assert saved.rev == 1 and on_hub(machines, hub.view) == [saved]
    op, payload, timeout = machines.calls[-1]
    assert (op, timeout, payload["op"]) == ("workspaces.write", 8.0, "save")
    assert payload["actor"]["role"] == "owner" and payload["device"] == "d1"
    count = len(machines.calls)
    assert hub.view() == [saved] and len(machines.calls) == count  # from the cache
    assert events == [("workspace.changed", {"id": "w", "rev": 1, "op": "save", "device": "d1"})]
    hub.save("v", "V", {}, None, PERSON)
    assert [w.id for w in hub.order(["v"], PERSON)] == ["v", "w"]
    hub.delete("v", 1, PERSON)
    assert [w.id for w in hub.view()] == ["w"]
    assert events[-1][1] == {"id": "v", "rev": 1, "op": "delete", "device": "d1"}


def test_errors_of_the_hub_come_through(machines: Machines, events: list) -> None:
    hub.save("w", "W", ROOT, None, PERSON)
    with pytest.raises(Conflict) as caught:
        hub.save("w", "W", ROOT, 7, PERSON)
    assert caught.value.current["rev"] == 1
    with pytest.raises(NotFound):
        hub.delete("none", None, PERSON)
    with pytest.raises(Refused, match="viewer"):
        hub.save("w", "W", ROOT, None, VIEWER)


def test_the_hub_down(machines: Machines, clock: FakeClock) -> None:
    hub.save("w", "W", ROOT, None, PERSON)
    machines.up = False
    with pytest.raises(Refused) as caught:
        hub.save("x", "X", ROOT, None, PERSON)
    assert caught.value.code == "host_down"
    assert caught.value.text == (  # a call that timed out may have landed
        "the machine that keeps workspaces (box2) does not answer; "
        "the change may not have been saved"
    )
    machines.status = "off"
    with pytest.raises(Refused) as caught:
        hub.save("x", "X", ROOT, None, PERSON)
    assert caught.value.text.endswith("does not answer; nothing was saved")
    clock.advance(31)
    assert [w.id for w in hub.view()] == ["w"] and hub.stale()
    count = len(machines.calls)
    clock.advance(10)
    assert hub.view() and hub.stale() and len(machines.calls) == count  # not asked again yet
    machines.up = True
    clock.advance(25)
    assert hub.view() and not hub.stale() and len(machines.calls) == count + 1


def test_a_first_view_with_the_hub_down_is_empty_and_stale(machines: Machines) -> None:
    machines.up = False
    assert hub.view() == [] and hub.stale()


def test_the_watcher_publishes_changes_made_elsewhere(
    machines: Machines, events: list, clock: FakeClock
) -> None:
    hub.watch()
    on_hub(machines, hub.save, "w", "W", ROOT, None, PERSON)
    hub.watch()
    assert events == [("workspace.changed", {"id": "w", "rev": 1, "op": "save"})]
    hub.watch()
    assert len(events) == 1
    on_hub(machines, hub.delete, "w", None, PERSON)
    machines.up = False
    hub.watch()
    assert len(events) == 1  # a stale copy says nothing
    machines.up = True
    clock.advance(31)
    hub.watch()
    assert events[-1][1] == {"id": "w", "rev": 1, "op": "delete"}


def test_the_watcher_publishes_a_new_order_alone(machines: Machines, events: list) -> None:
    for ident in ("a", "b"):
        on_hub(machines, hub.save, ident, ident.upper(), ROOT, None, PERSON)
    hub.watch()
    on_hub(machines, hub.order, ["b", "a"], PERSON)
    hub.watch()
    assert events[-1][1] == {"id": "", "rev": 0, "op": "order"}
    count = len(events)
    hub.watch()
    assert len(events) == count


def test_the_watcher_starts_from_what_the_page_was_given(machines: Machines, events: list) -> None:
    hub.view()
    on_hub(machines, hub.save, "w", "W", ROOT, None, PERSON)
    hub.watch()
    assert [data["id"] for _name, data in events] == ["w"]


def test_node_write_only_on_the_hub_and_only_well_formed(machines: Machines) -> None:
    with pytest.raises(Refused) as caught:
        hub.node_write({"op": "order", "ids": [], "from": "box2"})
    assert caught.value.code == "unsupported"
    machines.use("box2")
    owner = {"surface": "web", "human": True, "agent": None, "role": "owner"}
    for payload in (
        {"op": "drop"},
        {"op": "order", "ids": [1]},
        {"op": "delete", "id": "w", "expect_rev": "1"},
    ):
        with pytest.raises(Refused, match=r"workspaces\.write takes"):
            hub.node_write({**payload, "actor": owner, "from": "box1"})
    with pytest.raises(Refused) as caught:
        hub.node_write({"op": "order", "from": "box1", "actor": {**owner, "role": "viewer"}})
    assert caught.value.code == "viewer"
