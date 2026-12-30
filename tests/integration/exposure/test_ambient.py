"""Signing in with Tailscale through the whole pipeline, as `tailscale serve` would send it, with a
stand-in for the tailscale command."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agentctl_core.auth import csrf, totp
from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.exposure import TAILNET_V4, Plan
from agentctl_core.auth.sessions import cookie_name, marker_name
from agentctl_core.auth.types import Identity
from agentctl_core.kernel.config import Config
from agentctl_core.testing import web
from agentctl_core.web import bodies
from agentctl_core.web.app import RouteTable
from agentctl_core.web.pipeline import run
from agentctl_core.web.routes import devices, login
from agentctl_core.web.routes.contrib import ApiRoutes

HOST = "box1.example.com"
PUBLIC = f"https://{HOST}"
PEER = str(TAILNET_V4[7])
DAEMON = os.getuid() + 1
LOGIN = "alice@example.com"
REFUSED = {"error": "not allowed", "code": "denied"}
WHOIS = {
    "Node": {"StableID": "nNode1", "ComputedName": "phone"},
    "UserProfile": {"ID": 1234, "LoginName": LOGIN},
}


def fake_tailscale(directory: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    answers = directory / "answers.json"
    answers.write_text(json.dumps({"whois": {PEER: WHOIS}, "status": {"Self": {"ID": "nOwn"}}}))
    monkeypatch.setenv("FAKE_TAILSCALE_ANSWERS", str(answers))
    script = Path(__file__).with_name("fake_tailscale.py").read_text()
    command = directory / "tailscale"
    command.write_text(f"#!{sys.executable}\n{script}")
    command.chmod(0o755)
    return str(command)


class Client:
    """One browser behind `tailscale serve`: every request goes through every stage."""

    def __init__(self, server):
        self.server = server
        self.cookies: dict[str, str] = {}

    def call(self, method, path, body=None):
        context = self.server.context
        data = b"" if body is None else json.dumps(body).encode()
        sent = {
            "host": "localhost",
            "origin": PUBLIC,
            "x-forwarded-host": HOST,
            "x-forwarded-proto": "https",
            "x-forwarded-for": PEER,
            "tailscale-user-login": LOGIN,
            "content-type": "application/json",
            "content-length": str(len(data)),
            "cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items()),
        }
        token = self.cookies.get(cookie_name(context.instance, True))
        if token:
            sent[csrf.HEADER] = csrf.token_for(token)
        listener = run.Listener("unix:ts", "tailscale", "", 0, unix="/x/ts.sock", peers=(DAEMON,))
        table = RouteTable(self.server.booted.points.items("core.routes"))
        chunks = iter([{"type": "http.request", "body": data, "more_body": False}])

        async def receive():
            return next(chunks)

        async def go():
            with ThreadPoolExecutor(2) as pool:
                scope = run.Scope(
                    method,
                    path,
                    "",
                    sent,
                    len(sent),
                    500,
                    "unix",
                    listener,
                    run.Shared(pool),
                    peer_uid=DAEMON,
                )
                reader = bodies.BodyReader(receive, limit=65536, timeout=5.0)
                return await run.run(scope, table.match(method, path), reader, context)

        response = asyncio.run(go())
        for line in response.cookies:
            name, _, value = line.partition(";")[0].partition("=")
            if "Max-Age=0" in line:
                self.cookies.pop(name, None)
            else:
                self.cookies[name] = value
        return response.status, json.loads(response.body or b"null")

    def sign_in(self):
        return self.call("POST", "/login/tailscale/verify", {})

    def device(self):
        token = self.cookies.get(cookie_name(self.server.context.instance, True), "")
        return self.server.context.sessions.lookup(token)

    def auto(self):
        status, state = self.call("GET", "/login/state")
        assert status == 200
        return {m["id"]: m for m in state["methods"]}["tailscale"]["auto"]


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(login, "FAIL_FLOOR_S", 0.0)
    command = fake_tailscale(tmp_path, monkeypatch)
    settings = {"web": {"tailscale": {"bin": command}}}
    with web.InProcessServer([Auth(), ApiRoutes()], settings=settings) as server:
        context = server.context
        context.public_url = PUBLIC
        context.auth.plan = Plan((), PUBLIC, "tailnet", "tailnet", False, ())
        context.identities.add("tailscale", "1234", label=LOGIN)
        phone = Identity("tailscale", "1234", device_hint="nNode1", label="phone")
        context.identities.remember(phone, by="test")
        yield server


@pytest.fixture
def unknown(server):
    """The same, before the owner confirmed the machine."""
    server.context.identities.forget_machine("tailscale", "nNode1")
    return server


def paired(server):
    """A browser that was paired, which has a proof that the owner is at it."""
    token, device = server.context.sessions.issue(
        Identity("pair", "pair:t"), name="desk", role="owner", method="pair"
    )
    server.context.auth.stepup.prove(device.id, "pair")
    client = Client(server)
    client.cookies[cookie_name(server.context.instance, True)] = token
    return client


def test_the_login_is_a_device_that_knows_its_node(server):
    phone = Client(server)
    assert phone.auto() is True
    assert phone.sign_in()[0] == 200
    device = phone.device()
    assert (device.method, device.subject, device.device_hint) == ("tailscale", "1234", "nNode1")


def test_being_on_the_tailnet_is_no_proof_of_who_is_at_the_keyboard(server):
    phone = Client(server)
    phone.sign_in()
    status, answer = phone.call("POST", "/api/pair", {"via": "click"})
    assert (status, answer["code"], answer["methods"]) == (403, "step_up", ["code"])
    status, answer = phone.call("POST", "/api/login/step-up", {"method": "tailscale"})
    assert status == 400


def test_a_device_signed_out_by_another_stays_out_until_allowed(server):
    phone, desk = Client(server), paired(server)
    phone.sign_in()
    assert desk.call("POST", f"/api/devices/{phone.device().id}/revoke", {})[0] == 200
    assert phone.sign_in() == (403, REFUSED), "blocked looks like any other refusal"
    status, found = desk.call("GET", "/api/login")
    assert status == 200 and found["blocked"][0]["device_hint"] == "nNode1"
    body = {"provider": "tailscale", "device_hint": "nNode1"}
    assert desk.call("POST", "/api/login/unblock", body)[0] == 200
    assert phone.sign_in()[0] == 200


def test_allowing_again_needs_a_proof_and_a_code_from_the_host_is_one(server):
    phone, other = Client(server), Client(server)
    phone.sign_in()
    server.context.identities.block("tailscale", "nOther")
    body = {"provider": "tailscale", "device_hint": "nOther"}
    assert phone.call("POST", "/api/login/unblock", body)[1]["code"] == "step_up"
    code, _ = server.context.auth.stepup.new_code()
    assert phone.call("POST", "/api/login/step-up", {"method": "code", "code": code})[0] == 200
    assert phone.call("POST", "/api/login/unblock", body)[0] == 200
    assert other.sign_in()[0] == 200


def test_signing_out_is_not_a_ban_but_the_page_no_longer_signs_in_by_itself(server):
    phone = Client(server)
    phone.sign_in()
    assert phone.call("POST", "/api/session/logout", {})[0] == 200
    assert list(phone.cookies) == [marker_name(server.context.instance, True)]
    assert server.context.identities.list()["blocked"] == []
    assert phone.auto() is False
    assert phone.sign_in()[0] == 200, "a click still signs in"
    assert marker_name(server.context.instance, True) not in phone.cookies
    assert phone.auto() is True


def test_an_identity_that_is_not_listed_gets_the_same_words(server):
    server.context.identities.remove("tailscale", "1234")
    assert Client(server).sign_in() == (403, REFUSED)
    assert [e["code"] for e in server.context.audit.tail(5)][-1] == "not_owner"


NEW = {"error": "confirm this machine once", "code": "new_machine"}


def _code(server, **kind) -> str:
    return server.context.pairing.create(**kind).code


def test_a_new_machine_is_not_signed_in_until_a_code_from_the_host_confirms_it(unknown):
    phone = Client(unknown)
    assert phone.sign_in() == (403, NEW) and phone.device() is None
    body = {"code": _code(unknown), "confirm_machine": True}
    assert phone.call("POST", "/login/pair", body)[0] == 200
    device = phone.device()
    assert (device.method, device.device_hint) == ("tailscale", "nNode1")
    assert unknown.context.auth.stepup.fresh(device.id), "the code is a proof of the owner"
    again = Client(unknown)
    assert again.sign_in()[0] == 200, "remembered"
    assert unknown.context.auth.stepup.fresh(again.device().id) is None


def test_an_agent_on_a_new_machine_cannot_confirm_it_by_itself(unknown):
    """It has the machine's tailnet identity, but no code, passkey or password."""
    agent = Client(unknown)
    for path, body in (
        ("/login/tailscale/verify", {"confirm_machine": True}),
        ("/login/tailscale/verify", {"confirm_machine": True, "purpose": "enrol"}),
        ("/login/pair", {"code": "22222222", "confirm_machine": True}),
        ("/login/password/verify", {"password": "x" * 12, "confirm_machine": True}),
        ("/login/passkey/verify", {"confirm_machine": True}),
    ):
        assert agent.call("POST", path, body)[0] == 403
    for path in ("/api/pair", "/api/login/machines/forget", "/api/settings"):
        assert agent.call("POST", path, {"via": "click"})[0] == 401
    assert agent.cookies == {}
    assert unknown.context.identities.list()["machines"] == []


def test_a_viewers_code_or_a_plain_pairing_confirms_nothing(unknown):
    for body in (
        {"code": _code(unknown, role="viewer"), "confirm_machine": True},
        {"code": _code(unknown)},
        {"code": _code(unknown), "confirm_machine": "yes"},
    ):
        client = Client(unknown)
        assert client.call("POST", "/login/pair", body)[0] == 200
        assert client.device().method == "pair"
    assert Client(unknown).sign_in() == (403, NEW)


def test_a_password_confirms_only_with_an_authenticator_code(unknown):
    provider = unknown.context.login.provider("password")
    word = "a long enough password"
    provider.set_password(word, totp="off")
    unknown.context.identities.add("password", "owner")
    browser = Client(unknown)
    body = {"password": word, "confirm_machine": True}
    assert browser.call("POST", "/login/password/verify", body)[0] == 200
    assert browser.device().method == "password"
    assert Client(unknown).sign_in() == (403, NEW)
    secret = totp.new_secret()
    now = unknown.context.clock.now()
    codes = provider.set_password(word, totp=secret, otp=totp.at(secret, int(now // 30)))
    body["recovery"] = codes["recovery"][0]
    assert browser.call("POST", "/login/password/verify", body)[0] == 200
    assert Client(unknown).sign_in()[0] == 200


def test_nobody_is_locked_out_by_the_confirmation(unknown):
    """A code from the host signs in whatever Tailscale, the block list or the machine say."""
    unknown.context.identities.block("tailscale", "nNode1")
    blocked = Client(unknown)
    body = {"code": _code(unknown), "confirm_machine": True}
    assert blocked.call("POST", "/login/pair", body)[0] == 200
    assert blocked.device().method == "pair"
    assert Client(unknown).sign_in() == (403, REFUSED), "a code does not lift a block"
    unknown.context.identities.remove("tailscale", "1234")
    other = Client(unknown)
    body["code"] = _code(unknown)
    assert other.call("POST", "/login/pair", body)[0] == 200


def test_a_forgotten_machine_is_signed_out_and_asked_again(server):
    phone, desk = Client(server), paired(server)
    phone.sign_in()
    _, found = desk.call("GET", "/api/login")
    (machine,) = found["machines"]
    assert (machine["provider"], machine["device_hint"]) == ("tailscale", "nNode1")
    body = {"provider": "tailscale", "device_hint": "nNode1"}
    assert phone.call("POST", "/api/login/machines/forget", body)[1]["code"] == "step_up"
    assert desk.call("POST", "/api/login/machines/forget", body)[0] == 200
    assert phone.device() is None and phone.sign_in() == (403, NEW)
    assert desk.call("POST", "/api/login/machines/forget", body)[0] == 404


def test_only_the_configuration_turns_the_confirmation_off(unknown):
    login_service = unknown.context.login
    login_service._config = Config({"login": {"tailscale": {"confirm_new_machines": False}}})
    assert Client(unknown).sign_in()[0] == 200


def _password(server) -> None:
    server.context.login.provider("password").set_password("a long enough password", totp="off")
    server.context.identities.add("password", "owner")


def test_signing_others_out_needs_a_proof_where_a_method_for_one_exists(server, monkeypatch):
    monkeypatch.setattr(devices, "NEW_FOR_S", -1.0)  # nothing is new any more
    thief, victim = Client(server), paired(server)
    thief.sign_in()
    path = f"/api/devices/{victim.device().id}/revoke"
    many = {"ids": [victim.device().id], "confirm": True, "via": "click"}
    _password(server)
    for body, where in (({}, path), ({"from_notice": True}, path), (many, "/api/devices/revoke")):
        status, answer = thief.call("POST", where, body)
        assert (status, answer["code"]) == (403, "step_up")
        assert answer["methods"] == ["password", "code"]
    assert victim.device() is not None
    own = thief.device().id
    body = {"confirm_self": True}
    assert thief.call("POST", f"/api/devices/{own}/revoke", body)[0] == 200


def test_the_notice_about_a_new_device_signs_it_out_at_once(server):
    desk = Client(server)
    desk.sign_in()
    stranger = paired(server)
    _password(server)
    path = f"/api/devices/{stranger.device().id}/revoke"
    assert desk.call("POST", path, {})[1]["code"] == "step_up"
    assert desk.call("POST", path, {"from_notice": True})[0] == 200
    assert stranger.device() is None


def test_without_a_method_signing_others_out_asks_nothing(server):
    phone, desk = Client(server), paired(server)
    phone.sign_in()
    assert phone.call("POST", f"/api/devices/{desk.device().id}/revoke", {})[0] == 200


def test_revoking_one_session_of_a_browser_ends_them_all(server):
    first, second, desk = Client(server), Client(server), paired(server)
    first.sign_in()
    second.sign_in()
    ids = [first.device().id, second.device().id]
    ended = []
    server.booted.bus.subscribe("device.revoked", lambda e: ended.append(e.data["id"]), name="t")
    status, answer = desk.call("POST", f"/api/devices/{ids[0]}/revoke", {})
    assert status == 200 and answer["revoked"]["id"] == ids[0]
    assert [d["id"] for d in answer["also"]] == [ids[1]]
    server.booted.bus.drain()
    assert ended == ids, "open event streams hear of each"
    assert first.device() is None and second.device() is None
    assert first.sign_in() == (403, REFUSED) and desk.device() is not None


def test_an_old_session_of_the_same_machine_is_not_ended_without_a_proof(server, monkeypatch):
    old, young, thief = Client(server), Client(server), paired(server)
    old.sign_in()
    young.sign_in()
    monkeypatch.setattr(devices, "_new", lambda req: [young.device().id])
    _password(server)
    server.context.auth.stepup.forget(thief.device().id)
    path = f"/api/devices/{young.device().id}/revoke"
    status, answer = thief.call("POST", path, {"from_notice": True})
    assert (status, answer["code"]) == (403, "step_up")
    body = {"ids": [young.device().id], "confirm": True, "from_notice": True, "via": "click"}
    assert thief.call("POST", "/api/devices/revoke", body)[1]["code"] == "step_up"
    assert old.device() is not None and young.device() is not None


def test_an_offered_method_is_shown_and_refuses(unknown):
    phone, identities = Client(unknown), unknown.context.identities
    identities.remove("tailscale", "1234")

    def shown():
        return {m["id"]: m for m in phone.call("GET", "/login/state")[1]["methods"]}

    assert "tailscale" not in shown()
    identities.offer("tailscale", 600)
    assert shown()["tailscale"]["offered"] is True and phone.auto() is False
    assert phone.sign_in() == (403, REFUSED) and phone.device() is None
    line = unknown.context.audit.tail()[-1]
    assert (line["code"], line["args"]["subject"]) == ("not_owner", "1234")


def test_revoking_several_names_each_ended_session_once(server):
    clients = [Client(server) for _ in range(3)]
    for client in clients:
        client.sign_in()
    desk = paired(server)
    ids = [c.device().id for c in clients]
    body = {"ids": ids[:2], "confirm": True, "via": "click"}
    answer = desk.call("POST", "/api/devices/revoke", body)[1]
    assert sorted(d["id"] for d in answer["revoked"]) == sorted(ids)
