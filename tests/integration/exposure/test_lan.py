"""Plain HTTP on a home network: pairing works and nothing that sends a secret in clear does."""

from __future__ import annotations

import asyncio
import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from agentctl_core.auth import csrf
from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.exposure import Plan
from agentctl_core.testing import web
from agentctl_core.web import bodies
from agentctl_core.web.app import RouteTable
from agentctl_core.web.pipeline import run
from agentctl_core.web.routes import login
from agentctl_core.web.routes.contrib import ApiRoutes

ADDRESS = "192.0.2.10"
ORIGIN = f"http://{ADDRESS}:8790"
CLIENT = "192.0.2.77"
PASSWORD = "correct horse battery"
REFUSED = {"error": "not allowed", "code": "denied"}


class Backend(web.StubBackend):
    def hosts(self):
        return ()


def call(server, method, path, body=None, cookie=""):
    context = server.context
    data = b"" if body is None else json.dumps(body).encode()
    sent = {
        "host": f"{ADDRESS}:8790",
        "origin": ORIGIN,
        "content-type": "application/json",
        "content-length": str(len(data)),
        "cookie": cookie,
    }
    if cookie:
        sent[csrf.HEADER] = csrf.token_for(cookie.partition("=")[2])
    listener = run.Listener(f"{ADDRESS}:8790", "none", ADDRESS, 8790)
    table = RouteTable(server.booted.points.items("core.routes"))

    async def receive():
        return {"type": "http.request", "body": data, "more_body": False}

    async def go():
        with ThreadPoolExecutor(2) as pool:
            scope = run.Scope(
                method, path, "", sent, len(sent), 300, CLIENT, listener, run.Shared(pool)
            )
            reader = bodies.BodyReader(receive, limit=65536, timeout=5.0)
            return await run.run(scope, table.match(method, path), reader, context)

    response = asyncio.run(go())
    return response, json.loads(response.body or b"null")


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(login, "FAIL_FLOOR_S", 0.0)
    with web.InProcessServer([Auth(), ApiRoutes()], Backend()) as server:
        server.context.auth.plan = Plan((), "", "local", "lan", True, ())
        password = server.booted.points.get("core.login_providers", "password")
        password.set_password(PASSWORD, totp="off")
        server.context.identities.add("password", "owner")
        yield server


def test_the_page_offers_pairing_only_and_says_why(server):
    response, state = call(server, "GET", "/login/state")
    assert response.status == 200 and state["insecure"] is True
    methods = {m["id"]: m for m in state["methods"]}
    assert methods["pair"]["ok"] is True
    assert methods["password"]["ok"] is False and "plain HTTP" in methods["password"]["reason"]
    assert "passkey" not in methods, "none is enrolled, so none is mentioned"


@pytest.mark.parametrize("provider", ["password", "passkey"])
@pytest.mark.parametrize("step", ["begin", "verify"])
def test_no_secret_is_taken_in_clear(server, provider, step):
    response, answer = call(server, "POST", f"/login/{provider}/{step}", {"password": PASSWORD})
    assert (response.status, answer) == (403, REFUSED) and not response.cookies


def test_pairing_gives_a_short_session_without_secure(server):
    code = server.context.pairing.create(name="tv").code
    response, _ = call(server, "POST", "/login/pair", {"code": code})
    assert response.status == 200
    session = response.cookies[0]
    assert session.startswith("actl_") and "Secure" not in session
    assert int(re.search(r"Max-Age=(\d+)", session)[1]) <= 86400
    response, answer = call(server, "GET", "/api/session", cookie=session.partition(";")[0])
    assert answer["insecure"] is True and answer["exposure"] == "lan"
