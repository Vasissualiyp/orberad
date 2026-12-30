"""Session, login, pairing and devices over a real server."""

import base64
import time
from types import MappingProxyType, SimpleNamespace

import pytest

from agentctl_core.auth import csrf
from agentctl_core.auth.types import Availability, Identity
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Denied
from agentctl_core.model.types import HostRow
from agentctl_core.testing import web
from agentctl_core.web.routes import login
from agentctl_core.web.routes.contrib import ApiRoutes


class Backend:
    epoch = "a1b2c3"

    def subscribe(self, fn):
        return lambda: None

    def hosts(self):
        return (HostRow("box2"), HostRow("box1", local=True))


class Provider:
    id, label, kind = "sample", "Sample", "credential"
    needs = frozenset()
    settings = MappingProxyType({})

    def available(self, ctx):
        return Availability(True)

    def begin(self, ctx, body):
        return {"step": 1}

    def verify(self, ctx, body):
        if body.get("word") != "open":
            raise Denied("bad_word")
        return Identity("sample", "alice")

    def enrol(self, ctx, body):
        raise Denied("no")

    def forget(self, subject):
        pass


class Providing:
    id, owner = "sample", "sample"

    def register(self, api):
        api.points.contribute("core.login_providers", Provider())


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(login, "FAIL_FLOOR_S", 0.05)
    with web.InProcessServer([ApiRoutes(), Providing()], Backend()) as server:
        events = []
        server.booted.bus.subscribe("device.*", events.append)
        yield SimpleNamespace(server=server, http=server.session(), events=events)


def browser(world):
    return web.HttpSession(world.server.url)


def test_session(world):
    data = world.http.get("/api/session").json()
    assert data["role"] == "owner" and data["host"] == "box1" and data["read_only"] is False
    assert data["csrf"] == csrf.token_for(world.http.token)
    assert data["epoch"] == "a1b2c3" and data["interface"] == "1.18"
    assert data["license"] == "AGPL-3.0-or-later" and data["features"] == {}
    assert data["about"] == {"licence": "/about/licence", "source": "/about/source.tar.gz"}
    assert data["device"]["id"] and data["instance"] and data["version"]
    assert data["insecure"] is False and data["exposure"] == "local"
    viewer = world.server.session(role="viewer")
    assert viewer.get("/api/session").json()["read_only"] is True
    assert browser(world).get("/api/session").status == 401


def test_logout_revokes_this_device(world):
    reply = world.http.post("/api/session/logout", {})
    assert reply.json() == {"ok": True}
    session, marker = reply.cookies
    assert session.startswith("actl_") and "Max-Age=0" in session
    assert marker.startswith(f"actl_out_{world.server.context.instance}=1;")
    for part in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=2592000"):
        assert part in marker
    assert "Secure" not in marker
    assert world.http.get("/api/session").status == 401
    world.server.booted.bus.drain()
    assert [e.name for e in world.events] == ["device.revoked"]


def test_pairing_gives_a_session(world):
    link = world.server.pair_link(role="viewer")
    client = web.pair(world.server.url, link)
    assert client.get("/api/session").json()["role"] == "viewer"
    cookies = (
        browser(world)
        .post("/login/pair", {"code": world.server.pair_link().rpartition("=")[2]})
        .cookies
    )
    assert len(cookies) == 2 and "Max-Age=0" in cookies[1], "signing in clears the marker"
    reply = browser(world).post("/login/pair", {"code": link.rpartition("=")[2]})
    assert reply.status == 403, "a code works once"


@pytest.mark.parametrize("body", [{"code": "AAAAAAAA"}, {"code": 5}, {}, {"code": "x" * 500}])
def test_every_failed_pairing_looks_the_same(world, body):
    started = time.monotonic()
    reply = browser(world).post("/login/pair", body)
    assert time.monotonic() - started >= 0.05
    assert reply.status == 403
    assert reply.json() == {"error": "not allowed", "code": "denied"}
    assert "set-cookie" not in reply.headers


def test_pairing_is_refused_from_another_site(world):
    link = world.server.pair_link()
    body = {"code": link.rpartition("=")[2]}
    reply = browser(world).post("/login/pair", body, {"origin": "http://evil.example.com"})
    assert reply.status == 403 and reply.json()["code"] == "csrf"


def test_pairing_is_rate_limited(world):
    codes = [browser(world).post("/login/pair", {"code": "x"}).status for _ in range(12)]
    assert codes[:5] == [403] * 5 and codes[-1] == 429


def test_login_with_a_provider(world):
    client = browser(world)
    assert client.post("/login/sample/begin", {}).json() == {"step": 1}
    assert client.post("/login/sample/verify", {"word": "no"}).status == 403
    assert client.post("/login/sample/verify", {"word": "open"}).status == 403, "not listed"
    world.server.context.identities.add("sample", "alice")
    reply = client.post("/login/sample/verify", {"word": "open"})
    assert reply.status == 200 and reply.cookies[0].startswith("actl_")
    assert client.post("/login/none/begin", {}).status == 404


def test_pair_from_the_browser(world):
    reply = world.http.post("/api/pair", {"name": "tablet", "viewer": True, "via": "click"})
    data = reply.json()
    assert reply.status == 200, reply.body
    assert data["role"] == "viewer" and data["name"] == "tablet"
    assert data["link"] == f"{world.http.origin}/login#pair={data['code']}"
    kind, _, encoded = data["qr"].partition(",")
    assert kind == "data:image/svg+xml;base64"
    picture = base64.b64decode(encoded).decode()
    assert picture.startswith("<svg") and "#fff" in picture, "white under it in the dark too"
    assert 0 < data["expires_in_s"] <= 300 and data["expires_at"].startswith("20")
    assert web.pair(world.server.url, data["link"]).get("/api/session").status == 200
    audit = [e for e in world.server.context.audit.tail(100) if e["action"] == "pair.create"]
    assert audit[0]["result"] == "ok" and data["code"] not in str(audit)


def test_pair_needs_a_click_and_an_owner_and_is_limited(world):
    assert world.http.post("/api/pair", {}).json()["code"] == "human_only"
    viewer = world.server.session(role="viewer")
    assert viewer.post("/api/pair", {"via": "click"}).status == 403
    for _ in range(5):
        world.server.context.pairing.create()
    reply = world.http.post("/api/pair", {"via": "click"})
    assert reply.status == 409 and reply.json()["code"] == "busy"


def test_devices_and_revoke(world):
    other = world.server.session()
    data = world.http.get("/api/devices").json()
    assert len(data["devices"]) == 2 and data["revoked"] == []
    assert data["pairing"] == {"locked": False, "until": None, "outstanding": 0}
    current = next(d for d in data["devices"] if d["current"])
    victim = next(d for d in data["devices"] if not d["current"])
    assert world.server.session(role="viewer").get("/api/devices").status == 403

    reply = world.http.post(f"/api/devices/{victim['id']}/revoke", {})
    assert reply.json()["self"] is False and reply.json()["revoked"]["id"] == victim["id"]
    assert other.get("/api/session").status == 401
    world.server.booted.bus.drain()
    assert [e.data["id"] for e in world.events] == [victim["id"]]
    assert world.http.post("/api/devices/00000000/revoke", {}).status == 404

    reply = world.http.post(f"/api/devices/{current['id']}/revoke", {})
    assert reply.status == 400 and reply.json()["code"] == "confirm_required"
    reply = world.http.post(f"/api/devices/{current['id']}/revoke", {"confirm_self": True})
    assert reply.json()["self"] is True and "Max-Age=0" in reply.cookies[0]


def test_young_devices_are_new_to_the_others(world):
    other = world.server.session()
    data = world.http.get("/api/devices").json()
    current = next(d["id"] for d in data["devices"] if d["current"])
    assert data["new"] == [d["id"] for d in data["devices"] if d["id"] != current]
    assert other.get("/api/devices").json()["new"] == [current]
    world.server.context.clock = FakeClock(time.time() + 86401)
    assert world.http.get("/api/devices").json()["new"] == []
