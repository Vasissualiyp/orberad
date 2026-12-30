"""The notification routes over HTTP, the service `core.notify` and the served worker."""

import json
from types import SimpleNamespace

import pytest

from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import web
from agentctl_core.testing.fakepush import FakePush
from agentctl_core.web.notes import NotifyWeb
from agentctl_core.web.routes import notify as routes


class Routes:
    id = "test.notify-routes"
    owner = "core"  # only core may add routes under /api
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api):
        for route in routes.routes():
            api.points.contribute("core.routes", route)


class Backend(web.StubBackend):
    def now(self):
        return 1_900_000_000.0


@pytest.fixture
def push():
    with FakePush() as fake:
        yield fake


@pytest.fixture
def server(monkeypatch):
    from agentctl_core.notify.contrib import Notify

    monkeypatch.setenv("ACTL_PUSH_LOOPBACK", "1")
    with web.InProcessServer([Notify(), Routes(), NotifyWeb()], Backend()) as running:
        yield running


def subscription(push, token="t1"):
    _, p256dh, auth = push.browser_keys()
    keys = {"p256dh": p256dh, "auth": auth}
    return {"endpoint": push.endpoint(token), "expirationTime": None, "keys": keys}


def test_the_table_of_routes():
    found = {
        f"{r.method} {r.path}": (r.policy.role, r.policy.rate, r.policy.own_rate, r.policy.csrf)
        for r in routes.routes()
    }
    assert found == {
        "GET /api/notify": ("viewer", None, False, True),
        "POST /api/notify/subscribe": ("viewer", "push", False, True),
        "POST /api/notify/unsubscribe": ("viewer", "push", False, True),
        "POST /api/notify/settings": ("viewer", "push", False, True),
        "POST /api/notify/mute": ("viewer", "push", False, True),
        "POST /api/notify/test": ("viewer", "pushtest", False, True),
        "POST /api/notify/presence": ("viewer", "presence", True, True),
        "GET /sw.js": ("public", None, False, True),
        "GET /manifest.webmanifest": ("public", None, False, True),
    }
    assert all(r.policy.max_body == 8192 for r in routes.routes() if r.method == "POST")
    assert all(r.policy.audit is None for r in routes.routes())


def test_the_worker_is_served_as_one_classic_script():
    request = SimpleNamespace(app=SimpleNamespace(assets=SimpleNamespace(build="abc123")))
    reply = routes.worker(request)
    script = reply.body.decode()
    assert reply.content_type == "text/javascript"
    assert reply.headers == {"cache-control": "no-cache", "service-worker-allowed": "/"}
    assert "function readPayload" in script and "addEventListener('push'" in script
    assert not any(line.startswith(("export ", "import ")) for line in script.splitlines())
    assert "/answer" not in script and "/send" not in script
    assert "'abc123'" in script and "__BUILD__" not in script


@pytest.mark.parametrize("role", ["owner", "viewer"])
def test_a_device_manages_its_own_notifications(server, push, role):
    client = server.session(role=role)
    state = client.get("/api/notify").json()
    assert state["available"] and state["key"] and not state["subscribed"]
    assert {"id": "limited", "title": "Hit a usage limit", "default": False} in state["kinds"]
    assert {"id": "page", "per_device": True} in state["channels"]
    reply = client.post("/api/notify/subscribe", {"subscription": subscription(push)})
    assert (reply.status, reply.json()) == (200, {"subscribed": True}), reply.body
    text = client.get("/api/notify").body.decode()
    assert json.loads(text)["service"] == "other" and "/push/t1" not in text

    saved = client.post("/api/notify/settings", {"settings": {"show_text": True}}).json()
    assert saved["settings"]["show_text"] is True
    muted = client.post("/api/notify/mute", {"minutes": 60}).json()
    assert muted["muted_until"].startswith("20")
    assert client.post("/api/notify/mute", {"minutes": 0}).json() == {"muted_until": None}
    assert client.post("/api/notify/presence", {"visible": True}).json() == {}

    # a test goes out although the device is looking
    reply = client.post("/api/notify/test", {}).json()
    assert reply == {"status": 201, "ok": True, "dropped": False}
    assert push.received[0]["headers"]["urgency"] == "high"
    reply = client.post("/api/notify/unsubscribe", {})
    assert reply.json() == {"subscribed": False}
    reply = client.post("/api/notify/test", {}).json()
    assert reply == {"status": None, "ok": False, "dropped": False}

    audit = (Paths.from_env().auth_dir / "audit.jsonl").read_text()
    assert "notify/subscribe" in audit and "notify/unsubscribe" in audit
    assert "push/t1" not in audit and "p256dh" not in audit


def test_a_gone_subscription_is_dropped_by_a_test(server, push):
    client = server.session()
    client.post("/api/notify/subscribe", {"subscription": subscription(push)})
    push.status = 410
    reply = client.post("/api/notify/test", {}).json()
    assert reply == {"status": 410, "ok": False, "dropped": True}


def test_one_device_cannot_touch_another(server, push):
    first, second = server.session(), server.session()
    first.post("/api/notify/subscribe", {"subscription": subscription(push)})
    second.post("/api/notify/unsubscribe", {})
    assert first.get("/api/notify").json()["subscribed"]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("subscribe", {"subscription": {"endpoint": "x", "keys": {}}}),
        ("subscribe", {"subscription": {}, "device": "other"}),
        ("unsubscribe", {"device": "other"}),
        ("settings", {"settings": []}),
        ("mute", {"minutes": 10081}),
        ("mute", {"minutes": True}),
        ("test", {"device": "other"}),
        ("presence", {"visible": "yes"}),
    ],
)
def test_bad_bodies(server, path, body):
    assert server.session().post(f"/api/notify/{path}", body).status == 400


def test_a_bad_endpoint_says_why(server, push):
    sub = subscription(push)
    sub["endpoint"] = "https://192.0.2.1/x"
    reply = server.session().post("/api/notify/subscribe", {"subscription": sub})
    assert reply.status == 400 and "address" in reply.json()["error"]
    sub = subscription(push)
    sub["keys"]["auth"] = "c2hvcnQ"
    reply = server.session().post("/api/notify/subscribe", {"subscription": sub})
    assert reply.status == 400 and "16" in reply.json()["error"]


def test_the_guards_of_every_post(server):
    client = server.session()
    assert client.post("/api/notify/mute", {"minutes": 1}, {"origin": "null"}).status == 403
    assert client.post("/api/notify/mute", {"minutes": 1}, {"x-actl-csrf": "no"}).status == 403
    assert client.post("/api/notify/settings", b"{" + b" " * 9000 + b"}").status == 413
    assert web.HttpSession(server.url).post("/api/notify/test").status == 401
    reply = web.HttpSession(server.url).get("/sw.js")
    assert reply.status == 200 and reply.headers["service-worker-allowed"] == "/"


@pytest.mark.parametrize(
    ("path", "body", "allowed"),
    [("settings", {"settings": {}}, 12), ("test", {}, 3), ("presence", {"visible": False}, 30)],
)
def test_rate_limits(server, path, body, allowed):
    client = server.session()
    seen = [client.post(f"/api/notify/{path}", body).status for _ in range(allowed + 1)]
    assert seen == [200] * allowed + [429]


def test_without_the_library_nothing_is_subscribed(server, push, monkeypatch):
    from agentctl_core.notify import webpush

    monkeypatch.setattr(webpush, "available", lambda: False)
    client = server.session()
    state = client.get("/api/notify").json()
    assert (state["available"], state["key"]) == (False, None)
    reply = client.post("/api/notify/subscribe", {"subscription": subscription(push)})
    assert (reply.status, reply.json()["code"]) == (503, "unavailable")


def test_the_service_raises_a_note(server):
    server.session()
    service = server.booted.services.require("core.notify", ">=1,<2")
    assert service.note("sample-c.ping", "Ping", url="/app/x").startswith("n-")
