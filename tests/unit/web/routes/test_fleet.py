"""The fleet routes: list, event stream, watch, continue and hosts."""

import json
from types import SimpleNamespace

import pytest

from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Card, Fleet, HostRow, Turn, TurnPage
from agentctl_core.testing import web
from agentctl_core.web.routes.contrib import ApiRoutes
from agentctl_core.web.sse import Hub


def card(key, word="idle", kind="fake"):
    return Card(f"box1/{key}", "box1", key, key, kind, "idle", word, "t0")


class Backend:
    epoch = "a1b2c3"

    def __init__(self):
        self.cards = (card("a"), card("b", "limited"), card("c", "limited", "claude"))
        self.acted = []
        self.moved: set[str] = set()
        self.asked = []

    def subscribe(self, fn):
        return lambda: None

    def fleet(self, *, all=False):
        self.asked.append(all)
        return Fleet(self.cards, rev=4, epoch=self.epoch, all=all)

    def agent(self, ref):
        return SimpleNamespace(card=next(c for c in self.cards if ref in (c.ref, c.key)))

    def transcript(self, ref, **more):
        return TurnPage((Turn("1", text="hi"),), cursor="c")

    def act(self, ref, action, args, actor):
        if ref in self.moved:
            raise Refused("stale", "no")
        self.acted.append((ref, action))
        return {"card": self.agent(ref).card}

    def hosts(self):
        return (HostRow("box1", local=True),)

    def now(self):
        return 0.0


@pytest.fixture
def world():
    backend = Backend()
    with web.InProcessServer([ApiRoutes()], backend, hub=Hub) as server:
        yield SimpleNamespace(server=server, backend=backend, http=server.session())


def read(response, event):
    """The data of the next frame called `event`."""
    lines = []
    while True:
        line = response.readline().decode()
        assert line, "the stream ended"
        if line != "\n":
            lines.append(line.rstrip("\n"))
            continue
        fields = dict(row.split(": ", 1) for row in lines if ": " in row)
        lines = []
        if fields.get("event") == event:
            return json.loads(fields["data"])


def test_fleet_and_hosts(world):
    assert len(world.http.get("/api/fleet").json()["cards"]) == 3
    assert world.http.get("/api/fleet?all=1").json()["all"] is True
    assert world.http.get("/api/hosts").json()["hosts"][0]["name"] == "box1"


def test_events_and_watch(world):
    response = world.http.stream("/api/events?tab=t1&watch=a")
    try:
        assert response.status == 200
        assert response.getheader("content-type") == "text/event-stream"
        assert response.getheader("x-accel-buffering") == "no"
        assert response.readline() == b"retry: 3000\n"
        assert read(response, "hello")["epoch"] == "a1b2c3"
        assert len(read(response, "fleet")["upsert"]) == 3
        assert read(response, "turns")["agent"] == "box1/a"
        reply = world.http.post("/api/watch", {"agents": ["b"], "tab": "t1"})
        assert reply.status == 204 and reply.body == b""
        assert read(response, "turns")["agent"] == "box1/b"
    finally:
        response.connection.close()


def test_the_ninth_stream_of_a_device_is_refused(world):
    streams = [world.http.stream("/api/events") for _ in range(8)]
    try:
        assert [s.status for s in streams] == [200] * 8
        ninth = world.http.stream("/api/events")
        assert ninth.status == 429 and json.loads(ninth.read())["code"] == "streams"
        ninth.connection.close()
    finally:
        for stream in streams:
            stream.connection.close()


def test_watch_limits_and_viewers(world):
    assert world.http.post("/api/watch", {"agents": ["a"] * 11}).status == 400
    assert world.http.post("/api/watch", {"agents": [1]}).status == 400
    assert world.http.post("/api/watch", {}).status == 400
    viewer = world.server.session(role="viewer")
    assert viewer.post("/api/watch", {"agents": []}).status == 204
    assert world.http.get("/api/events?watch=" + ",".join("abcdefghijk")).status == 400


def test_continue_acts_on_the_limited(world):
    reply = world.http.post("/api/continue", {})
    assert reply.json() == {"continued": ["box1/b", "box1/c"]}
    assert world.backend.acted == [("box1/b", "continue"), ("box1/c", "continue")]
    reply = world.http.post("/api/continue", {"kind": "claude"})
    assert reply.json() == {"continued": ["box1/c"]}
    world.backend.moved.add("box1/b")  # one that moved on does not stop the others
    assert world.http.post("/api/continue", {}).json() == {"continued": ["box1/c"]}


def test_continue_with_a_backend_that_cannot(world):
    def refuse(*args):
        raise NotImplementedError("planned: continuing")

    world.backend.act = refuse
    assert world.http.post("/api/continue", {}).status == 501
