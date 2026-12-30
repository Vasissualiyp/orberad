"""The login page's routes, called directly, over a login service that only answers as told."""

from __future__ import annotations

import json
import logging
import time
from types import SimpleNamespace

import pytest

from agentctl_core.auth.audit import Audit
from agentctl_core.auth.ratelimit import BASE_LIMITS, RateLimiter
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.types import Device, Identity
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import Denied, NotFound, RateLimited, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor
from agentctl_core.testing import web
from agentctl_core.web.assets import AssetIndex
from agentctl_core.web.http import Request
from agentctl_core.web.pages import Pages
from agentctl_core.web.routes import login
from agentctl_core.web.routes.contrib import ApiRoutes

INSTANCE = "0123456789ab"
PUBLIC = "https://agents.example.com"


class Login:
    """LoginService as far as these routes use it."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.fails: Exception | None = None
        self.calls: list[tuple] = []
        self.found = [
            {"id": "pair", "label": "Pairing code", "kind": "code", "ok": True, "reason": ""}
        ]

    def methods(self, ctx, *, signed_out=False):
        self.calls.append(("methods", signed_out))
        return self.found

    def _session(self, ctx, method):
        if self.fails:
            raise self.fails
        return self.sessions.issue(
            Identity(method, "someone"), name="laptop", role="owner", method=method
        )

    def pair(self, code, ctx, *, name=None, confirm_machine=False, confirm_method=None):
        self.calls.append(("pair", code, name))
        return self._session(ctx, "pair")

    def login(self, provider_id, ctx, body):
        self.calls.append(("login", provider_id, dict(body), ctx))
        return self._session(ctx, provider_id)

    def begin(self, provider_id, ctx, body, *, purpose):
        self.calls.append(("begin", provider_id, purpose))
        if self.fails:
            raise self.fails
        return {"attempt": "a1"}


REAL_FLOOR = login.FAIL_FLOOR_S  # before the fixture below shortens it


def test_a_refusal_takes_at_least_the_time_of_a_password_hash() -> None:
    assert REAL_FLOOR >= 0.3


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(login, "FAIL_FLOOR_S", 0.05)


@pytest.fixture
def app():
    paths = Paths.from_env()
    paths.ensure()
    clock = FakeClock()
    sessions = SessionStore(paths, clock=clock)
    plan = SimpleNamespace(cls="local", public_url="", listeners=())
    return SimpleNamespace(
        clock=clock,
        instance=INSTANCE,
        sessions=sessions,
        audit=Audit(paths, clock=clock),
        limiter=RateLimiter(BASE_LIMITS, clock=clock),
        login=Login(sessions),
        auth=SimpleNamespace(plan=plan, setup=None),
        log=logging.getLogger("test"),
    )


def request(app, *, json_body=None, origin="http://localhost:8790", params=None, **fields):
    defaults = {
        "method": "POST",
        "path": "/login",
        "params": params or {},
        "query": {},
        "headers": {},
        "body": b"",
        "json": json_body,
        "actor": Actor("web", role="viewer"),
        "device": None,
        "listener": "tcp",
        "client": "192.0.2.7",
        "origin": origin,
        "app": app,
    }
    return Request(**{**defaults, **fields})


def state(app, **fields):
    answer = login.state(request(app, method="GET", **fields))
    return json.loads(answer.body)


def method(ident, *, enrolled=True, ok=True, **extra):
    return {
        "id": ident,
        "label": ident.title(),
        "kind": "credential",
        "ok": ok,
        "reason": "",
        "enrolled": enrolled,
        **extra,
    }


def test_the_state_offers_only_what_is_enrolled_and_only_known_fields(app):
    app.auth.plan.cls = "public"
    app.login.found += [
        method("passkey", ok=False),
        method("password", totp=True, hint="secret internals"),
        method("tailscale", enrolled=False),
    ]
    data = state(app)
    assert [m["id"] for m in data["methods"]] == ["pair", "passkey", "password"]
    assert data["methods"][2]["totp"] is True and "hint" not in data["methods"][2]
    # a stranger learns neither how exposed this server is nor what runs it
    text = json.dumps(data)
    assert "public" not in text and "exposure" not in text and "version" not in text
    assert data["setup"] is None


@pytest.mark.parametrize(
    ("origin", "link", "rp_id", "insecure"),
    [
        ("http://127.0.0.1:8790", "http://localhost:8790/login", "", False),
        ("http://[::1]:8790", "http://localhost:8790/login", "", False),
        ("https://127.0.0.1", "https://localhost/login", "", False),
        ("http://localhost:8790", None, "localhost", False),
        (PUBLIC, None, "agents.example.com", False),
        ("http://192.0.2.10:8790", None, "", True),
        ("http://box1.example.com:8790", None, "box1.example.com", True),
    ],
)
def test_the_address_decides_the_banners_and_the_rp_id(app, origin, link, rp_id, insecure):
    data = state(app, origin=origin)
    assert (data["localhost"], data["rp_id"], data["insecure"]) == (link, rp_id, insecure)


@pytest.mark.parametrize("cookie", [f"actl_out_{INSTANCE}=1", f"x=1; actl_out_{INSTANCE}=1"])
def test_the_signed_out_marker_is_told_to_the_providers(app, cookie):
    state(app, headers={"cookie": cookie})
    state(app)
    assert [c[1] for c in app.login.calls] == [True, False]


def setup_state(app, **fields):
    app.auth.plan.public_url = PUBLIC
    fields = {"state": "waiting", "until": app.clock.now() + 900, "ttl": 900.0, **fields}
    app.auth.setup = SimpleNamespace(allowed=("passkey", "password"), totp_required=True, **fields)
    return app.auth.setup


def test_setup_offers_what_would_count_from_this_page(app):
    setup_state(app)
    here = state(app, origin=PUBLIC)["setup"]
    assert here["allowed"] == ["passkey", "password"] and here["rp_id"] == "agents.example.com"
    assert here["paired"] is False and here["totp_required"] is True
    assert here["until"].startswith("20") and here["total_s"] == 900.0
    # a passkey made at localhost would not work at the public name
    assert state(app)["setup"]["allowed"] == ["password"]
    assert state(app, origin="http://192.0.2.10:8790")["setup"]["allowed"] == []
    paired = Device("setup", "laptop", "owner", "setup", "", "", "")
    assert state(app, device=paired)["setup"]["paired"] is True


@pytest.mark.parametrize("ended", ["done", "expired", "aborted"])
def test_an_ended_setup_is_not_shown(app, ended):
    setup_state(app, state=ended)
    assert state(app)["setup"] is None


def test_the_setup_code_gives_the_setup_cookie_and_no_other(app):
    given = {}

    def redeem(code, *, name=None):
        given.update(code=code, name=name)
        return "tok_en-1" if code == "ABCD-EFGH" else None

    setup_state(app, redeem=redeem)
    body = {"code": "ABCD-EFGH", "name": "  my\nlaptop "}
    answer = login.setup_code(request(app, json_body=body, origin=PUBLIC))
    assert answer.status == 200 and given["name"] == "my laptop"
    (cookie,) = answer.cookies
    assert cookie.startswith(f"__Host-actl_setup_{INSTANCE}=tok_en-1;")
    for part in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=900", "Secure"):
        assert part in cookie
    wrong = login.setup_code(request(app, json_body={"code": "ZZZZ-ZZZZ"}))
    app.auth.setup = None
    gone = login.setup_code(request(app, json_body={"code": "ABCD-EFGH"}))
    assert wrong.status == gone.status == 403 and wrong.body == gone.body
    assert not wrong.cookies and not gone.cookies
    lines = app.audit.tail(10)
    assert [e["result"] for e in lines if e["action"] == "setup.pair"] == [
        "ok",
        "denied",
        "denied",
    ]
    assert "ABCD" not in json.dumps(lines) and "ZZZZ" not in json.dumps(lines)


CAUSES = [
    Denied("bad_code"),
    Denied("locked"),
    Denied("blocked"),
    Denied("not_owner"),
    Denied("challenge"),
    Denied("unavailable"),
    Denied("funnel"),
    Refused("bad_request", "a detail that would tell why"),
]


REFUSALS = [
    pytest.param(route, cause, id=f"{route}-{type(cause).__name__}-{cause.code}")
    for route in ("verify", "begin", "pair")
    for cause in CAUSES
    if not (route == "pair" and isinstance(cause, Refused))  # pairing raises Denied only
]


@pytest.mark.parametrize(("route", "cause"), REFUSALS)
def test_every_refusal_is_the_same_and_takes_its_time(app, route, cause):
    app.login.fails = cause
    req = request(app, json_body={"code": "x"}, params={"provider": "password"})
    started = time.monotonic()
    answer = getattr(login, route)(req)
    assert time.monotonic() - started >= 0.05
    assert answer.status == 403 and not answer.cookies
    assert json.loads(answer.body) == {"error": "not allowed", "code": "denied"}


@pytest.mark.parametrize("body", [{}, {"code": 5}, {"code": None}, None])
def test_a_pairing_without_a_code_never_reaches_the_service(app, body):
    assert login.pair(request(app, json_body=body)).status == 403
    assert app.login.calls == []


def test_waiting_and_unknown_providers_pass_through(app):
    for cause in (RateLimited(30), NotFound("no such login method")):
        app.login.fails = cause
        req = request(app, json_body={}, params={"provider": "x"})
        with pytest.raises(type(cause)):
            login.verify(req)


def test_wrong_codes_of_one_ipv6_network_share_their_limit(app):
    app.login.fails = Denied("bad_code")
    with pytest.raises(RateLimited):
        for n in range(1, 40):
            login.pair(request(app, json_body={"code": "x"}, client=f"2001:db8:1:2::{n:x}"))
    login.pair(request(app, json_body={"code": "x"}, client="2001:db8:1:3::1"))


@pytest.mark.parametrize(("origin", "secure"), [("http://localhost:8790", False), (PUBLIC, True)])
def test_signing_in_sets_the_session_and_clears_the_marker(app, origin, secure):
    req = request(app, json_body={"x": 1}, origin=origin, params={"provider": "password"})
    answer = login.verify(req)
    session, marker = answer.cookies
    prefix = "__Host-" if secure else ""
    assert session.startswith(f"{prefix}actl_{INSTANCE}=")
    assert marker.startswith(f"{prefix}actl_out_{INSTANCE}=;") and "Max-Age=0" in marker
    for cookie in (session, marker):
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        assert ("; Secure" in cookie) is secure
    assert "set-cookie" not in answer.headers
    assert app.login.calls[0][1:3] == ("password", {"x": 1})


def test_the_provider_is_told_what_the_pipeline_proved(app):
    app.auth.plan.cls = "tailnet"
    headers = {
        "tailscale-user-login": "alice@example.com",
        "user-agent": "u" * 300,
        "cookie": "secret=1",
        "accept": "*/*",
    }
    ctx = login.context(
        request(app, headers=headers, origin=PUBLIC, trust="tailscale", client_port=4321)
    )
    assert dict(ctx.headers) == {"tailscale-user-login": "alice@example.com"}
    assert (ctx.trust, ctx.client_port, ctx.exposure) == ("tailscale", 4321, "tailnet")
    assert ctx.secure and ctx.rp_id == "agents.example.com" and len(ctx.user_agent) == 200
    app.auth = None
    plain = login.context(request(app, origin="http://192.0.2.10:8790"))
    assert (plain.exposure, plain.secure, plain.rp_id) == ("local", False, "")


def test_the_return_from_a_provider_is_the_login_page():
    booted = boot_pages()
    assets = AssetIndex.build(booted.points.items("core.assets"))
    with web.InProcessServer([ApiRoutes(), Pages()], assets=assets) as server:
        reply = web.HttpSession(server.url).get("/login/sample/callback?state=zz-state-zz&code=def")
    assert reply.status == 200 and reply.headers["content-type"].startswith("text/html")
    assert b"login/main.js" in reply.body and b"zz-state-zz" not in reply.body


def boot_pages():
    paths = Paths.from_env()
    paths.ensure()
    return boot([CorePoints(), Pages()], paths=paths, config=config.load(paths))
