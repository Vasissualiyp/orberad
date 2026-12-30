"""The routes of one agent over a real server: shapes, validation, policies, audit, planned."""

import json
from types import SimpleNamespace

import pytest

from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Card, PaneText, Turn, TurnPage
from agentctl_core.testing import web
from agentctl_core.web.backend import AgentView, OutboxFile, ToolText, Upload
from agentctl_core.web.realbackend import AgentsBackend
from agentctl_core.web.routes.contrib import ApiRoutes

CARD = Card("box1/fake-a", "box1", "fake-a", "abcd", "fake", "idle", "idle", "t0")
AGENT = "/api/agents/box1/fake-a"


class Backend:
    epoch = "a1b2c3"

    def __init__(self):
        self.calls = []
        self.fail = None

    def subscribe(self, fn):
        return lambda: None

    def fleet(self, *, all=False):
        from agentctl_core.model.types import Fleet

        return Fleet((CARD,), rev=1, epoch=self.epoch)

    def _note(self, *call):
        self.calls.append(call)
        if self.fail:
            raise self.fail

    def agent(self, ref):
        self._note("agent", ref)
        return AgentView(CARD, {"key": "fake-a"})

    def transcript(self, ref, **more):
        self._note("transcript", ref, more)
        return TurnPage((Turn("1", text="**x**"),), cursor="c1", kind="fake")

    def tool_output(self, ref, tool_ref):
        self._note("tool", ref, tool_ref)
        return ToolText("out", 3, False)

    def screen(self, ref, **more):
        self._note("screen", ref, more)
        return PaneText("<hi>", cols=80, rows=24, ts=5.0)

    def act(self, ref, action, args, actor):
        self._note("act", ref, action, dict(args), actor)
        return {"card": CARD, "sent": True}

    def upload(self, ref, name, chunks, length, batch, actor):
        data = b"".join(chunks)
        self._note("upload", ref, name, data, length, batch)
        return Upload("batch", name, f"x/{name}", f"/tmp/{name}", len(data), "text/plain", True)

    def outbox(self, ref):
        self._note("outbox", ref)
        return (OutboxFile("r.txt", 3, 1.0),)

    def outbox_open(self, ref, name):
        self._note("outbox_open", ref, name)
        return iter([b"ab", b"c"]), 3


@pytest.fixture
def world():
    backend = Backend()
    with web.InProcessServer([ApiRoutes()], backend) as server:
        yield SimpleNamespace(server=server, backend=backend, http=server.session())


def audit(server, action):
    return [e for e in server.context.audit.tail(100) if e["action"] == action]


def test_reading(world):
    http = world.http
    view = http.get(AGENT).json()
    assert view["card"]["ref"] == "box1/fake-a" and view["record"] == {"key": "fake-a"}
    page = http.get(f"{AGENT}/transcript?since=c0&before=&limit=999").json()
    assert page["cursor"] == "c1" and page["turns"][0]["html"] == "<p><strong>x</strong></p>"
    assert world.backend.calls[-1][2] == {
        "since": "c0",
        "before": None,
        "limit": 200,
        "around": None,
    }
    assert http.get(f"{AGENT}/tool?ref=r1").json() == {
        "text": "out",
        "bytes": 3,
        "truncated": False,
    }
    screen = http.get(f"{AGENT}/screen?lines=10&ansi=0").json()
    assert set(screen) == {"text", "html", "cols", "rows", "alt", "ts"}
    assert "&lt;hi&gt;" in screen["html"] and screen["cols"] == 80
    assert world.backend.calls[-1][2] == {"lines": 10, "ansi": False}
    assert http.get(f"{AGENT}/outbox").json() == {
        "files": [{"name": "r.txt", "size": 3, "mtime": 1.0}]
    }


@pytest.mark.parametrize("path", ["/transcript?limit=ten", "/screen?lines=-1", "/tool"])
def test_bad_queries(world, path):
    reply = world.http.get(AGENT + path)
    assert reply.status == 400 and reply.json()["code"] == "bad_request"


@pytest.mark.parametrize(
    ("action", "body", "args"),
    [
        ("send", {"text": "hi"}, {"text": "hi"}),
        (
            "send",
            {"text": "hi", "expect_since": "t0", "attachments": [{"rel": "a"}]},
            {"text": "hi", "expect_since": "t0", "attachments": [{"rel": "a"}]},
        ),
        (
            "kill",
            {"confirm": True, "via": "click", "expect_since": "t0", "confirm_sid": "abcd"},
            {"expect_since": "t0", "confirm_sid": "abcd"},
        ),
        (
            "answer",
            {"confirm": True, "via": "key", "expect_since": "t0", "choice": "1"},
            {"expect_since": "t0", "choice": "1"},
        ),
        (
            "answer",
            {
                "confirm": True,
                "via": "key",
                "expect_since": "t0",
                "choice": "1",
                "label": "Yes",
            },
            {"expect_since": "t0", "choice": "1", "label": "Yes"},
        ),
        ("mark", {"state": None}, {"state": None}),
        ("mark", {"state": "done"}, {"state": "done"}),
        ("seen", {}, {}),
        ("pin", {"pinned": False}, {"pinned": False}),
        ("label", {"label": None}, {"label": None}),
        ("name", {"name": "n"}, {"name": "n"}),
    ],
)
def test_actions(world, action, body, args):
    reply = world.http.post(f"{AGENT}/{action}", body)
    assert reply.status == 200, reply.body
    assert reply.json()["card"]["ref"] == "box1/fake-a"
    call = next(c for c in world.backend.calls if c[0] == "act")
    assert call[1:4] == ("box1/fake-a", action, args)
    actor = call[4]
    assert actor.surface == "web" and actor.device
    assert actor.human is (action in ("kill", "answer"))


@pytest.mark.parametrize(
    ("action", "body", "field"),
    [
        ("send", {}, "text"),
        ("send", {"text": 3}, "text"),
        ("send", {"text": "x", "attachments": [1]}, "attachments"),
        ("kill", {"via": "click", "confirm": True}, "expect_since"),
        ("answer", {"via": "click", "confirm": True}, "expect_since"),
        ("mark", {}, "state"),
        ("pin", {"pinned": "yes"}, "pinned"),
        ("label", {"label": 1}, "label"),
    ],
)
def test_validation_names_the_field(world, action, body, field):
    reply = world.http.post(f"{AGENT}/{action}", body)
    assert reply.status == 400 and field in reply.json()["error"], reply.body


def test_kill_needs_a_persons_click_and_a_confirmation(world):
    body = {"confirm": True, "expect_since": "t0"}
    assert world.http.post(f"{AGENT}/kill", body).json()["code"] == "human_only"
    reply = world.http.post(f"{AGENT}/kill", {"via": "click", "expect_since": "t0"})
    assert reply.json()["code"] == "confirm_required"
    assert not [c for c in world.backend.calls if c[0] == "act"]


def test_viewers_csrf_and_origin(world):
    viewer = world.server.session(role="viewer")
    assert viewer.get(AGENT).status == 200
    assert viewer.post(f"{AGENT}/send", {"text": "x"}).json()["code"] == "viewer"
    reply = world.http.post(f"{AGENT}/send", {"text": "x"}, {"x-actl-csrf": "0" * 32})
    assert reply.status == 403 and reply.json()["code"] == "csrf"
    reply = world.http.post(f"{AGENT}/send", {"text": "x"}, {"origin": "http://evil.example.com"})
    assert reply.status == 403
    assert not [c for c in world.backend.calls if c[0] == "act"]


def test_audit_lines(world):
    world.http.post(f"{AGENT}/send", {"text": "x"})
    world.backend.fail = Refused("stale", "moved on", state="done", state_since="t9")
    reply = world.http.post(f"{AGENT}/send", {"text": "x"})
    assert reply.status == 409
    assert reply.json() == {
        "error": "moved on",
        "code": "stale",
        "state": "done",
        "state_since": "t9",
    }
    lines = audit(world.server, "agent.send")
    assert [(e["result"], e["code"], e["target"]) for e in lines] == [
        ("ok", None, "box1/fake-a"),
        ("error", "stale", "box1/fake-a"),
    ]


def test_errors_of_the_backend(world):
    world.backend.fail = NotFound("no agent")
    assert world.http.get(AGENT).status == 404
    world.backend.fail = TimeoutError()
    assert world.http.get(AGENT).status == 504


def test_upload(world):
    headers = {"content-type": "application/octet-stream"}
    reply = world.http.post(f"{AGENT}/upload?name=a.txt&dir=b1", b"hello", headers)
    assert reply.status == 200 and reply.json()["bytes"] == 5
    assert world.backend.calls[-1] == ("upload", "box1/fake-a", "a.txt", b"hello", 5, "b1")
    assert world.http.post(f"{AGENT}/upload?name=a.txt", b"x").status == 400  # JSON type
    for name in ("", "..%2Fx", "a%2Fb", ".hidden", "a%00"):
        http = world.server.session()  # uploads are rate limited per device
        reply = http.post(f"{AGENT}/upload?name={name}", b"x", headers)
        assert reply.status == 400, name


def test_outbox_download(world):
    reply = world.http.get(f"{AGENT}/outbox/r%20%C3%A9.txt")
    assert reply.status == 200 and reply.body == b"abc"
    assert reply.headers["content-type"] == "application/octet-stream"
    assert reply.headers["content-disposition"].startswith("attachment;")
    assert audit(world.server, "agent.outbox")
    for name in (".env", "a%5Cb", "%2e%2e%2fx"):
        assert world.http.get(f"{AGENT}/outbox/{name}").status in (400, 404), name


def test_the_real_backend_says_what_is_planned():
    with web.InProcessServer([ApiRoutes()], AgentsBackend(bus=None)) as server:
        http = server.session()
        replies = [
            http.get("/api/groups"),
            http.post("/api/groups", {"op": "new"}),
        ]
        for reply in replies:
            assert reply.status == 501, (reply.status, reply.body)
            assert json.loads(reply.body)["code"] == "planned"
