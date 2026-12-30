"""The sign-in methods routes, over real device, identity and audit files and providers that only
keep what these routes read."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from types import SimpleNamespace

import pytest

from agentctl_core.auth import exposure
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.exposure import Enrolled, Problem
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.types import Identity, Subject
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Denied, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor
from agentctl_core.web.http import HttpError, Request
from agentctl_core.web.routes import account, login

PUBLIC = "https://agents.example.com"
KEY = base64.urlsafe_b64encode(b"credential-one").decode().rstrip("=")
KEY_ID = hashlib.sha256(b"credential-one").hexdigest()[:8]


class Passkeys:
    id, kind, label = "passkey", "credential", "Passkey"

    def __init__(self):
        self.rows = [
            {
                "id": KEY_ID,
                "label": "Phone",
                "rp_id": "agents.example.com",
                "created": "2030-01-01T00:00:00Z",
                "last_used": None,
                "transports": ["internal"],
                "public": "KEY-BYTES",
                "counter": 3,
            }
        ]

    def passkeys(self):
        return self.rows


class Passwords:
    id, kind, label = "password", "credential", "Password"

    def __init__(self):
        self.known = {"set": False, "set_at": None, "totp": False, "recovery_left": 0}
        self.made = 0

    def state(self):
        return dict(self.known)

    def new_recovery_codes(self):
        self.made += 1
        return [f"AAAAA-AAAA{n}" for n in range(10)]

    def take_recovery_codes(self):
        fresh, self.fresh = getattr(self, "fresh", []), []
        return fresh


class Login:
    def __init__(self, sessions, identities):
        self.sessions, self.identities = sessions, identities
        self.providers = {
            "passkey": Passkeys(),
            "password": Passwords(),
            "tailscale": SimpleNamespace(id="tailscale", kind="ambient", label="Tailscale"),
            "sso": SimpleNamespace(id="sso", kind="redirect", label="Example SSO"),
        }
        self.calls: list[tuple] = []
        self.counted = Enrolled()
        self.fails: Exception | None = None

    def provider(self, provider_id):
        try:
            return self.providers[provider_id]
        except KeyError:
            raise NotFound("no such login method") from None

    def methods(self, ctx, *, signed_out=False):
        return [{"id": "pair", "label": "Pairing code", "kind": "code", "ok": True, "reason": ""}]

    def enrolled(self):
        return self.counted

    def begin(self, provider_id, ctx, body, *, purpose):
        self.calls.append(("begin", provider_id, dict(body), purpose))
        if provider_id == "password" and body.get("totp") == "new":
            return {"secret": "ABCD", "otpauth": "otpauth://totp/x?secret=ABCD"}
        return {}

    def enrol(self, provider_id, ctx, body, *, by):
        self.calls.append(("enrol", provider_id, dict(body), by))
        if self.fails:
            raise self.fails
        return Subject(provider_id, "owner", "Password")

    def revoke_method(self, method, subject=None, *, keep=None):
        return self.sessions.revoke_where(method=method, subject=subject, keep=keep)

    def step_up(self, device, method, ctx, body):
        self.calls.append(("step_up", method, dict(body)))
        if self.fails:
            raise self.fails
        return 1_900_000_600.0

    def remove(self, provider_id, subject, *, keep=None, by):
        self.calls.append(("remove", provider_id, subject, keep, by))
        return self.sessions.revoke_all(keep=keep, reason="method_removed")


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(login, "FAIL_FLOOR_S", 0.05)


@pytest.fixture
def app():
    paths = Paths.from_env()
    paths.ensure()
    clock = FakeClock()
    sessions = SessionStore(paths, clock=clock)
    identities = Identities(paths, clock=clock)
    events: list = []
    plan = SimpleNamespace(cls="local", public_url="", listeners=())
    stepup = SimpleNamespace(fresh=lambda device_id: None)
    return SimpleNamespace(
        clock=clock,
        instance="0123456789ab",
        sessions=sessions,
        identities=identities,
        audit=Audit(paths, clock=clock),
        login=Login(sessions, identities),
        auth=SimpleNamespace(plan=plan, setup=None, stepup=stepup),
        bus=SimpleNamespace(publish=events.append),
        events=events,
        log=logging.getLogger("test"),
    )


def signed_in(app, method="pair", subject="pair:x", name="laptop", role="owner"):
    _, device = app.sessions.issue(Identity(method, subject), name=name, role=role, method=method)
    return device


def request(app, *, json_body=None, device=None, provider="password", origin=PUBLIC, **fields):
    defaults = {
        "method": "POST",
        "path": "/api/login",
        "params": {"provider": provider},
        "query": {},
        "headers": {},
        "body": b"",
        "json": json_body if json_body is not None else {},
        "actor": Actor("web", role="owner"),
        "device": device or signed_in(app),
        "listener": "tcp",
        "client": "192.0.2.7",
        "origin": origin,
        "app": app,
    }
    return Request(**{**defaults, **fields})


def read(answer):
    return json.loads(answer.body)


def test_the_overview_lists_every_method_without_a_secret(app):
    app.identities.add("passkey", KEY, label="Phone")
    app.identities.add("password", "owner")
    app.identities.add("tailscale", "1234", label="alice@example.com")
    app.identities.block("tailscale", "nNode1")
    signed_in(app, "passkey", KEY)
    signed_in(app, "tailscale", "1234")
    app.login.providers["password"].known = {
        "set": True,
        "set_at": "2030-01-01T00:00:00Z",
        "totp": True,
        "recovery_left": 8,
        "hash": "scrypt$x",
    }
    app.auth.plan.cls, app.auth.plan.public_url = "public", PUBLIC
    app.auth.plan.listeners = (
        SimpleNamespace(address="127.0.0.1:8790", trust="proxy", cls="public", tls_cert=""),
    )
    app.auth.stepup.fresh = lambda device_id: 1_900_000_600.0
    data = read(account.overview(request(app, method="GET")))
    assert data["exposure"] == {
        "class": "public",
        "public_url": PUBLIC,
        "listeners": [
            {"address": "127.0.0.1:8790", "trust": "proxy", "class": "public", "tls": False}
        ],
        "insecure": False,
    }
    (key,) = data["passkeys"]
    assert key["id"] == KEY_ID and key["here"] is True and key["devices"] == 1
    assert data["password"]["devices"] == 0 and data["password"]["recovery_left"] == 8
    assert [(e["provider"], e["subject"], e["devices"]) for e in data["identities"]] == [
        ("tailscale", "1234", 1)
    ]
    assert data["blocked"][0]["device_hint"] == "nNode1" and data["blocked"][0]["label"] == ""
    assert data["step_up"]["until"].startswith("20") and data["rp_id"] == "agents.example.com"
    text = json.dumps(data)
    assert "KEY-BYTES" not in text and "scrypt" not in text and "hash" not in text
    assert (
        read(account.overview(request(app, origin="http://localhost:8790")))["passkeys"][0]["here"]
        is False
    )


def _way(kind, needs=(), **extra):
    return SimpleNamespace(kind=kind, needs=frozenset(needs), **extra)


def test_the_overview_names_the_identity_methods_that_are_switched_on(app):
    app.login.providers |= {
        "tailscale": _way("ambient", ["listener:tailscale"], id="tailscale", label="Tailscale"),
        "sso": _way("redirect", ["public_url"], id="sso", label="Example SSO"),
        "proxy": _way("ambient", ["listener:proxy"], id="proxy", label="Proxy", sso=True),
        "unset": _way("redirect", id="unset", label="Unset", configured=False),
        "pin": _way("credential", id="pin", label="PIN"),
    }
    listed = [{"id": name, "label": name} for name in ("pair", *app.login.providers)]
    app.login.methods = lambda ctx, *, signed_out=False: listed

    def ways():
        return read(account.overview(request(app, method="GET")))["identity_methods"]

    assert ways() == []
    app.auth.plan.listeners = (
        SimpleNamespace(address="192.0.2.1:8790", trust="tailscale", cls="tailnet", tls_cert=""),
    )
    assert ways() == [{"id": "tailscale", "label": "Tailscale"}]
    app.auth.plan.public_url = PUBLIC
    assert [w["id"] for w in ways()] == ["tailscale", "sso"]


def test_the_overview_without_a_runtime_is_a_local_server(app):
    app.auth = None
    data = read(account.overview(request(app, origin="http://localhost:8790")))
    assert data["exposure"]["class"] == "local" and data["step_up"] == {"until": None}


@pytest.mark.parametrize(
    "body",
    [
        {"method": "code", "code": "ABCD-EFGH"},
        {"method": "password", "password": "p"},
        {"method": "passkey", "attempt": "a", "credential": {}},
    ],
    ids=lambda b: b["method"],
)
def test_a_step_up_answers_until_when_it_holds(app, body):
    answer = account.step_up(request(app, json_body=body))
    assert read(answer)["until"].startswith("20")
    assert app.login.calls == [("step_up", body["method"], body)]


@pytest.mark.parametrize("cause", [Denied("bad_code"), Denied("viewer"), Refused("busy", "why")])
def test_a_refused_step_up_says_only_that(app, cause):
    app.login.fails = cause
    started = time.monotonic()
    answer = account.step_up(request(app, json_body={"method": "code", "code": "x"}))
    assert time.monotonic() - started >= 0.05
    assert answer.status == 403 and read(answer) == {"error": "not allowed", "code": "denied"}


@pytest.mark.parametrize("body", [{}, {"method": "tailscale"}, {"method": 3}])
def test_a_step_up_takes_three_methods_only(app, body):
    with pytest.raises(HttpError) as refused:
        account.step_up(request(app, json_body=body))
    assert refused.value.status == 400 and app.login.calls == []


def test_only_a_passkey_has_a_first_step(app):
    account.step_up_begin(request(app, json_body={"method": "passkey"}))
    assert app.login.calls[0][1::2] == ("passkey", "step_up")
    with pytest.raises(HttpError):
        account.step_up_begin(request(app, json_body={"method": "password"}))


@pytest.mark.parametrize("handler", [account.enrol_begin, account.enrol])
@pytest.mark.parametrize("provider", ["tailscale", "sso"])
def test_identities_are_added_on_the_host_only(app, handler, provider):
    with pytest.raises(Refused) as refused:
        handler(request(app, provider=provider, json_body={"subject": "999"}))
    assert "on the host" in refused.value.text
    assert app.login.calls == [] and app.identities.list()["items"] == []


@pytest.mark.parametrize("handler", [account.enrol_begin, account.enrol])
@pytest.mark.parametrize(
    ("provider", "origin"),
    [
        ("password", "http://192.0.2.10:8790"),
        ("passkey", "http://192.0.2.10:8790"),
        ("passkey", "http://127.0.0.1:8790"),
    ],
)
def test_nothing_is_enrolled_where_it_cannot_work(app, handler, provider, origin):
    with pytest.raises(Refused):
        handler(request(app, provider=provider, origin=origin))
    assert app.login.calls == []


def test_a_new_secret_comes_with_its_qr_code(app):
    body = {"password": "a long password", "totp": "new"}
    data = read(account.enrol_begin(request(app, json_body=body)))
    assert data["secret"] == "ABCD" and data["qr"].startswith("data:image/svg+xml;base64,")
    assert app.login.calls[0][3] == "enrol"


def test_the_internet_wants_an_authenticator_code_with_a_password(app):
    app.auth.plan.cls = "public"
    with pytest.raises(Refused):
        account.enrol_begin(request(app, json_body={"password": "p", "totp": "off"}))
    assert app.login.calls == []


def test_recovery_codes_come_only_with_a_new_secret(app):
    assert "recovery" not in read(account.enrol(request(app, json_body={"otp": "123456"})))
    app.login.providers["password"].fresh = ["AAAAA-AAAAA"] * 10
    data = read(account.enrol(request(app, json_body={"otp": "123456"})))
    assert len(data["recovery"]) == 10 and app.login.providers["password"].made == 0


def test_a_changed_password_signs_out_the_others_that_used_the_old_one(app):
    mine = signed_in(app, "password", "owner", "mine")
    other = signed_in(app, "password", "owner", "other")
    paired = signed_in(app, name="paired")
    app.login.providers["password"].known["set"] = True
    account.enrol(request(app, device=mine))
    left = {d.id for d in app.sessions.devices()}
    assert mine.id in left and paired.id in left and other.id not in left
    assert [e.data["id"] for e in app.events] == [other.id]


def test_a_first_password_signs_nobody_out(app):
    signed_in(app, "password", "owner")
    account.enrol(request(app))
    assert app.events == []


def test_a_failed_enrolment_changes_nothing(app):
    app.login.providers["password"].known["set"] = True
    signed_in(app, "password", "owner")
    app.login.fails = Denied("otp")
    with pytest.raises(Denied):
        account.enrol(request(app, json_body={"otp": "000000"}))
    assert app.events == [] and app.login.providers["password"].made == 0


def in_setup(app, *, totp_required=True):
    finished: list = []
    app.auth.plan.public_url, app.auth.plan.cls = PUBLIC, "public"
    app.auth.setup = SimpleNamespace(
        state="paired",
        allowed=("passkey", "password"),
        totp_required=totp_required,
        finish=lambda: finished.append(True),
    )
    device = SimpleNamespace(id="setup", role="owner", method="setup", name="laptop")
    return device, finished


@pytest.mark.parametrize("handler", [account.enrol_begin, account.enrol])
def test_a_setup_passkey_must_count_for_the_public_name(app, handler):
    device, finished = in_setup(app)
    with pytest.raises(Refused) as refused:
        handler(request(app, provider="passkey", device=device, origin="http://localhost:8790"))
    assert "would not count for agents.example.com" in refused.value.text
    assert app.login.calls == [] and finished == []


def test_setup_refuses_a_password_without_a_code(app):
    device, _ = in_setup(app)
    with pytest.raises(Refused):
        account.enrol_begin(request(app, device=device, json_body={"password": "p", "totp": "off"}))


def test_the_first_method_ends_setup(app):
    device, finished = in_setup(app)
    answer = account.enrol(request(app, device=device, json_body={"otp": "123456"}))
    assert finished == [True] and app.login.calls[0][3] == "setup"
    (cookie,) = answer.cookies
    assert cookie.startswith("__Host-actl_setup_0123456789ab=;") and "Max-Age=0" in cookie
    assert [e["action"] for e in app.audit.tail(5)] == ["setup.end"]


def fitting(plan, enrolled):
    """The rule of the class "public", as the exposure check has it."""
    ok = (
        "agents.example.com" in enrolled.passkey_rp_ids
        or (enrolled.password and enrolled.totp)
        or enrolled.sso
        or (plan.cls != "public" and (enrolled.identities or enrolled.owner_devices))
    )
    return [] if ok else [Problem("no_method", "no method", "add one")]


@pytest.fixture
def counted(app, monkeypatch):
    monkeypatch.setattr(exposure, "check", fitting)
    app.auth.plan.cls, app.auth.plan.public_url = "public", PUBLIC
    app.identities.add("passkey", KEY)
    app.identities.add("sso", "iss alice")
    app.identities.add("tailscale", "1234")
    app.login.providers["password"].known.update(set=True, totp=True)
    return app


ALL = Enrolled(
    passkey_rp_ids=("agents.example.com",), password=True, totp=True, identities=1, sso=1
)


@pytest.mark.parametrize(
    ("provider", "subject", "others"),
    [
        ("passkey", KEY_ID, {"password": False, "totp": False, "sso": 0}),
        ("passkey", KEY, {"password": False, "totp": False, "sso": 0}),
        ("password", "owner", {"passkey_rp_ids": (), "sso": 0}),
        ("sso", "iss alice", {"passkey_rp_ids": (), "password": False, "totp": False}),
    ],
)
def test_the_last_method_that_fits_cannot_be_removed(counted, provider, subject, others):
    from dataclasses import replace

    counted.login.counted = replace(ALL, **others)
    with pytest.raises(Refused) as refused:
        account.remove(request(counted, provider=provider, json_body={"subject": subject}))
    assert refused.value.code == "last_method" and "the internet" in refused.value.text
    assert counted.login.calls == []


@pytest.mark.parametrize(
    ("provider", "subject", "removed"),
    [("passkey", KEY_ID, KEY), ("password", "x", "x"), ("tailscale", "1234", "1234")],
)
def test_a_method_with_another_left_is_removed(counted, provider, subject, removed):
    counted.login.counted = ALL
    mine = signed_in(counted)
    req = request(counted, provider=provider, device=mine, json_body={"subject": subject})
    data = read(account.remove(req))
    assert data["removed"] is True
    assert counted.login.calls == [("remove", provider, removed, mine.id, mine.id)]


def test_devices_that_leave_with_a_method_no_longer_count(counted, monkeypatch):
    seen: list[Enrolled] = []
    monkeypatch.setattr(exposure, "check", lambda plan, e: seen.append(e) or [])
    mine = signed_in(counted, "tailscale", "1234")
    signed_in(counted, "tailscale", "1234")
    signed_in(counted)
    counted.login.counted = Enrolled(identities=1, owner_devices=3)
    account.remove(
        request(counted, provider="tailscale", device=mine, json_body={"subject": "1234"})
    )
    assert (seen[0].identities, seen[0].owner_devices) == (0, 2)


@pytest.mark.parametrize(
    ("provider", "subject"),
    [("passkey", "00000000"), ("tailscale", "9"), ("nobody", "1")],
)
def test_what_is_not_there_cannot_be_removed(counted, provider, subject):
    with pytest.raises(NotFound):
        account.remove(request(counted, provider=provider, json_body={"subject": subject}))
    assert counted.login.calls == []


def test_no_password_cannot_be_removed(app):
    with pytest.raises(NotFound):
        account.remove(request(app, json_body={"subject": "owner"}))


def test_new_recovery_codes_need_the_authenticator_code(app):
    with pytest.raises(Refused):
        account.recovery(request(app))
    app.login.providers["password"].known["totp"] = True
    assert len(read(account.recovery(request(app)))["recovery"]) == 10


def test_a_blocked_device_is_allowed_again(app):
    app.identities.add("tailscale", "1234")
    app.identities.block("tailscale", "nNode1")
    body = {"provider": "tailscale", "device_hint": "nNode1"}
    assert read(account.unblock(request(app, json_body=body))) == {"ok": True}
    assert app.identities.list()["blocked"] == []
    with pytest.raises(HttpError):
        account.unblock(request(app, json_body={"provider": "tailscale"}))


def test_every_change_of_a_method_needs_a_fresh_proof():
    changes = [r for r in account.routes() if r.method == "POST"]
    open_routes = {"/login/setup", "/api/login/step-up", "/api/login/step-up/begin"}
    for route in changes:
        assert route.policy.step_up is (route.path not in open_routes), route.path
