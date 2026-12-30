"""Everything that is meant to work once, sent twice to a running server."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest
from tests.integration.exposure.sample_redirect import ISSUER, SUB, SampleSso
from tests.integration.exposure.softauthn import Authenticator

from agentctl_core.auth import totp
from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.setup import SetupState
from agentctl_core.auth.stepup import StepUp
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.web import HttpSession, InProcessServer
from agentctl_core.web.contrib import WebCore
from agentctl_core.web.pages import Pages
from agentctl_core.web.routes.contrib import ApiRoutes

PASSWORD = "correct horse battery staple"


@pytest.fixture
def server() -> Iterator[InProcessServer]:
    with InProcessServer([Auth(), WebCore(), ApiRoutes(), Pages(), SampleSso()]) as found:
        yield found


def browser(server: InProcessServer) -> HttpSession:
    """At a name, which passkeys need."""
    return HttpSession(f"http://localhost:{server.port}/")


def paired(server: InProcessServer) -> HttpSession:
    """A paired device, which holds a proof for the next ten minutes."""
    made, client = server.session(), browser(server)
    client.cookie, client.token = made.cookie, made.token
    return client


def twice(client: HttpSession, path: str, body: Any) -> tuple[int, int]:
    return client.post(path, body).status, client.post(path, body).status


def test_a_passkey_ceremony_cannot_be_replayed(server) -> None:
    owner, key = paired(server), Authenticator()
    origin = owner.origin
    asked = owner.post("/api/login/passkey/enrol/begin", {"label": "key"}).json()
    body = {"attempt": asked["attempt"], "credential": key.create(asked, origin)}
    assert twice(owner, "/api/login/passkey/enrol", body) == (200, 403)

    stranger = browser(server)
    asked = stranger.post("/login/passkey/begin", {}).json()
    body = {"attempt": asked["attempt"], "credential": key.get(asked, origin)}
    assert stranger.post("/login/passkey/verify", body).status == 200
    assert stranger.post("/login/passkey/verify", body).status == 403


def test_a_pairing_code_cannot_be_replayed(server) -> None:
    code = server.context.pairing.create().code
    assert twice(browser(server), "/login/pair", {"code": code}) == (200, 403)


def test_a_step_up_code_cannot_be_replayed(server) -> None:
    owner = paired(server)
    code, _ = StepUp(Paths.from_env()).new_code()
    body = {"method": "code", "code": code}
    assert twice(owner, "/api/login/step-up", body) == (200, 403)


def test_a_setup_code_cannot_be_replayed(server) -> None:
    setup = SetupState(
        clock=server.context.clock, allowed=("passkey", "password"), totp_required=False
    )
    server.context.auth.setup = setup
    assert browser(server).post("/login/setup", {"code": setup.code}).status == 200
    assert browser(server).post("/login/setup", {"code": setup.code}).status == 403


def test_an_authenticator_step_cannot_be_replayed(server) -> None:
    password = server.context.login.provider("password")
    secret, step = totp.new_secret(), int(time.time()) // 30
    password.set_password(PASSWORD, totp=secret, otp=totp.at(secret, step))
    Identities(Paths.from_env()).add("password", "owner", by="cli")
    used = {"password": PASSWORD, "otp": totp.at(secret, step)}
    assert browser(server).post("/login/password/verify", used).status == 403, "used at enrolment"
    fresh = {"password": PASSWORD, "otp": totp.at(secret, step + 1)}
    assert twice(browser(server), "/login/password/verify", fresh) == (200, 403)


def test_a_redirect_state_cannot_be_replayed(server) -> None:
    Identities(Paths.from_env()).add("sample-sso", f"{ISSUER} {SUB}", by="cli")
    client = browser(server)
    begun = client.post("/login/sample-sso/begin", {}).json()
    back = client.get(begun["redirect"]).headers["location"]
    body = dict(parse_qsl(urlsplit(back).query))
    assert twice(client, "/login/sample-sso/verify", body) == (200, 403)
