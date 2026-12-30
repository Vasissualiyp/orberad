from __future__ import annotations

import dataclasses
import json
import stat
from typing import Any

import pytest
from fido2.utils import websafe_decode, websafe_encode
from tests.integration.exposure.softauthn import UP, UV, Authenticator

from agentctl_core.auth.audit import Audit
from agentctl_core.auth.challenges import PER_CLIENT
from agentctl_core.auth.passkey import MAX_PASSKEYS, PasskeyProvider
from agentctl_core.auth.types import LoginContext, Subject
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Denied, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore

ORIGIN = "http://localhost:8790"
CTX = LoginContext(
    public_origin=ORIGIN,
    secure=True,
    rp_id="localhost",
    listener="default",
    trust="none",
    client="192.0.2.7",
)
PUBLIC = dataclasses.replace(
    CTX, public_origin="https://box1.example.com", rp_id="box1.example.com"
)


class World:
    def __init__(self) -> None:
        self.paths, self.clock = Paths.from_env(), FakeClock()
        self.provider = PasskeyProvider(self.paths, self.clock)
        self.key = Authenticator()
        self.audit = Audit(self.paths, clock=self.clock)

    def begin(self, purpose: str, ctx: LoginContext = CTX, **extra: Any) -> dict[str, Any]:
        return self.provider.begin(ctx, {"purpose": purpose, **extra})

    def enrolment(self, ctx: LoginContext = CTX, **how: Any) -> dict[str, Any]:
        options = self.begin("enrol", ctx)
        credential = self.key.create(options, ctx.public_origin, **how)
        return {"attempt": options["attempt"], "credential": credential}

    def add(self, ctx: LoginContext = CTX, **how: Any) -> Subject:
        return self.provider.enrol(ctx, self.enrolment(ctx, **how))

    def assertion(
        self, purpose: str = "login", ctx: LoginContext = CTX, **how: Any
    ) -> dict[str, Any]:
        options = self.begin(purpose, ctx)
        credential = self.key.get(options, how.pop("origin", ctx.public_origin), **how)
        return {"purpose": purpose, "attempt": options["attempt"], "credential": credential}

    def stored(self) -> dict[str, Any]:
        return json.loads((self.paths.auth_dir / "passkeys.json").read_text())

    def denied(self, body: Any, ctx: LoginContext = CTX) -> str:
        with pytest.raises(Denied) as refusal:
            self.provider.verify(ctx, body)
        return refusal.value.code


@pytest.fixture
def world() -> World:
    return World()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"secure": False}, "Passkeys need HTTPS, or localhost on this computer."),
        ({"rp_id": ""}, "open http://localhost:8790."),
        ({"rp_id": "127.0.0.1"}, "open http://localhost:8790."),
        ({"rp_id": "::1"}, "open http://localhost:8790."),
        ({"rp_id": "192.0.2.10", "public_origin": "https://192.0.2.10"}, "localhost:443."),
    ],
)
def test_where_passkeys_cannot_work(world, change, reason) -> None:
    ctx = dataclasses.replace(CTX, **change)
    state = world.provider.available(ctx)
    assert not state.ok
    assert state.reason.endswith(reason)
    for purpose in ("login", "enrol", "step_up"):
        with pytest.raises(Denied):
            world.begin(purpose, ctx)
    assert world.provider.available(CTX).ok


def test_enrol_then_sign_in(world) -> None:
    options = world.begin("enrol", label="Laptop")
    public = options["publicKey"]
    assert public["rp"] == {"name": "agentctl-core", "id": "localhost"}
    assert public["user"]["name"] == "owner"
    assert public["authenticatorSelection"]["residentKey"] == "required"
    assert public["authenticatorSelection"]["userVerification"] == "required"
    assert public["attestation"] == "none"
    assert [p["alg"] for p in public["pubKeyCredParams"]] == [-7, -8, -257]
    json.dumps(options)  # ready for a browser
    credential = world.key.create(options, ORIGIN, transports=["internal", "warp", "usb"])
    subject = world.provider.enrol(CTX, {"attempt": options["attempt"], "credential": credential})
    assert subject == Subject("passkey", credential["rawId"], "Laptop")

    asked = world.begin("login")
    assert asked["publicKey"]["userVerification"] == "required"
    assert asked["publicKey"]["rpId"] == "localhost"
    assert not asked["publicKey"].get("allowCredentials")
    body = {"attempt": asked["attempt"], "credential": world.key.get(asked, ORIGIN)}
    world.clock.advance(60)
    identity = world.provider.verify(CTX, body)
    assert (identity.provider, identity.subject, identity.amr, identity.label) == (
        "passkey",
        subject.subject,
        ("passkey",),
        "Laptop",
    )
    row = world.stored()["items"][subject.subject]
    assert set(row) == set(
        ["public", "counter", "rp_id", "label", "transports", "created", "last_used"]
    )
    assert row["transports"] == ["usb", "internal"]
    assert row["last_used"] > row["created"]
    assert len(websafe_decode(world.stored()["user_handle"])) == 16


def test_the_file_is_private_and_the_only_one(world, monkeypatch) -> None:
    opened = []
    real = JsonStore._load

    def load(store):
        opened.append(store.path.name)
        return real(store)

    monkeypatch.setattr(JsonStore, "_load", load)
    world.add()
    world.provider.verify(CTX, world.assertion())
    world.provider.passkeys()
    assert set(opened) == {"passkeys.json"}
    path = world.paths.auth_dir / "passkeys.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(world.paths.auth_dir.stat().st_mode) == 0o700


def test_one_user_handle_and_known_keys_are_excluded(world) -> None:
    first = world.add()
    handle = world.stored()["user_handle"]
    public = world.begin("enrol")["publicKey"]
    assert public["user"]["id"] == handle
    assert [c["id"] for c in public["excludeCredentials"]] == [first.subject]
    elsewhere = world.begin("enrol", PUBLIC)["publicKey"]
    assert elsewhere["user"]["id"] == handle
    assert not elsewhere.get("excludeCredentials")


def test_labels(world) -> None:
    assert world.add().label == "Passkey 1"
    body = world.enrolment()
    assert world.provider.enrol(CTX, {**body, "label": " My\nkey " + "x" * 99}).label == (
        "My key " + "x" * 33
    )
    body = world.enrolment()
    assert world.provider.enrol(CTX, {**body, "label": {"not": "text"}}).label == "Passkey 3"


def test_a_challenge_works_once(world) -> None:
    body = world.enrolment()
    world.provider.enrol(CTX, body)
    with pytest.raises(Denied) as again:
        world.provider.enrol(CTX, body)
    assert again.value.code == "challenge"
    body = world.assertion()
    world.provider.verify(CTX, body)
    assert world.denied(body) == "challenge"


def test_a_failed_answer_uses_the_challenge_up(world) -> None:
    world.add()
    body = world.assertion()
    broken = {**body, "credential": {}}
    assert world.denied(broken) == "unknown"
    assert world.denied(body) == "challenge"


@pytest.mark.parametrize(
    ("begun", "used"), [("login", "step_up"), ("step_up", "login"), ("enrol", "login")]
)
def test_a_challenge_for_another_purpose(world, begun, used) -> None:
    world.add()
    options = world.begin(begun)
    body = world.assertion()
    body = {**body, "attempt": options["attempt"], "purpose": used}
    assert world.denied(body) == "challenge"


def test_a_login_challenge_cannot_enrol(world) -> None:
    body = world.enrolment()
    body["attempt"] = world.begin("login")["attempt"]
    with pytest.raises(Denied) as refusal:
        world.provider.enrol(CTX, body)
    assert refusal.value.code == "challenge"


@pytest.mark.parametrize("purpose", ["enrol", "other", 3, None])
def test_verify_refuses_other_purposes(world, purpose) -> None:
    world.add()
    body = {**world.assertion(), "purpose": purpose}
    assert world.denied(body) == "purpose"


def test_begin_refuses_an_unknown_purpose(world) -> None:
    with pytest.raises(Denied):
        world.begin("other")


@pytest.mark.parametrize(
    "change",
    [
        {"public_origin": "http://localhost:9999"},
        {"public_origin": "https://box1.example.com"},
        {"rp_id": "box1.example.com"},
    ],
)
def test_begun_here_answered_there(world, change) -> None:
    world.add()
    body = world.assertion()
    assert world.denied(body, dataclasses.replace(CTX, **change)) == "challenge"


def test_old_and_unknown_attempts(world) -> None:
    world.add()
    body = world.assertion()
    world.clock.advance(120)
    assert world.denied(body) == "challenge"
    assert world.denied({**world.assertion(), "attempt": "unknown"}) == "challenge"


@pytest.mark.parametrize(
    ("how", "code"),
    [
        ({"flags": UP}, "assertion"),
        ({"flags": UV}, "assertion"),
        ({"cross_origin": True}, "assertion"),
        ({"origin": "http://localhost:9999"}, "assertion"),
        ({"origin": "http://evil.localhost:8790"}, "assertion"),
    ],
)
def test_bad_assertions(world, how, code) -> None:
    world.add()
    assert world.denied(world.assertion(**how)) == code


@pytest.mark.parametrize("how", [{"flags": UP}, {"flags": UV}, {"cross_origin": True}])
def test_bad_registrations(world, how) -> None:
    with pytest.raises(Denied) as refusal:
        world.add(**how)
    assert refusal.value.code == "registration"
    assert world.provider.passkeys() == []


def test_registration_from_another_origin(world) -> None:
    options = world.begin("enrol")
    credential = world.key.create(options, "http://localhost:9999")
    with pytest.raises(Denied):
        world.provider.enrol(CTX, {"attempt": options["attempt"], "credential": credential})


def test_a_wrong_signature(world) -> None:
    world.add()
    body = world.assertion()
    other = world.assertion()
    body["credential"]["response"]["signature"] = other["credential"]["response"]["signature"]
    assert world.denied(body) == "assertion"


@pytest.mark.parametrize("handle", [None, "", websafe_encode(bytes(16)), 5])
def test_the_user_handle_must_be_ours(world, handle) -> None:
    world.add()
    body = world.assertion()
    if handle is None:
        del body["credential"]["response"]["userHandle"]
    else:
        body["credential"]["response"]["userHandle"] = handle
    assert world.denied(body) == "user"


@pytest.mark.parametrize("raw_id", [None, 5, ["a"], "A" * 1025, "unknown"])
def test_unknown_credential(world, raw_id) -> None:
    world.add()
    body = world.assertion()
    body["credential"]["rawId"] = raw_id
    assert world.denied(body) == "unknown"


def test_the_same_id_stored_for_another_site(world) -> None:
    subject = world.add()

    def move(data):
        data["items"][subject.subject]["rp_id"] = "box1.example.com"
        return data

    world.provider._store.update(move)
    assert world.denied(world.assertion()) == "unknown"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"attempt": 5},
        {"attempt": ["x"], "credential": "text"},
        {"credential": {"rawId": "x", "response": None}},
    ],
)
def test_malformed_bodies(world, body) -> None:
    world.add()
    attempt = world.begin("login")["attempt"]
    assert world.denied(body) == "challenge"
    with pytest.raises(Denied):
        world.provider.verify(CTX, {"attempt": attempt, **body, "credential": "text"})
    with pytest.raises(Denied):
        world.provider.enrol(CTX, {**body, "attempt": world.begin("enrol")["attempt"]})


@pytest.mark.parametrize(
    "response",
    [None, "text", {}, {"userHandle": "?"}, {"authenticatorData": 5}, {"clientDataJSON": "!"}],
)
def test_malformed_credentials(world, response) -> None:
    world.add()
    body = world.assertion()
    if isinstance(response, dict) and response:
        response = {**body["credential"]["response"], **response}
    body["credential"]["response"] = response
    assert world.denied(body) in ("user", "assertion")


@pytest.mark.parametrize(
    ("counters", "noted"),
    [((0, 0), 0), ((1, 2), 0), ((5, 3), 1), ((3, 3), 1), ((5, 0), 1), ((0, 4), 0)],
)
def test_a_counter_going_back_is_noted_not_refused(world, counters, noted) -> None:
    subject = world.add()
    for counter in counters:
        assert world.provider.verify(CTX, world.assertion(counter=counter))
    lines = [line for line in world.audit.tail() if line["action"] == "passkey.counter"]
    assert len(lines) == noted
    assert all(line["result"] == "error" for line in lines)
    assert world.stored()["items"][subject.subject]["counter"] == max(counters)


def test_at_most_fifty(world) -> None:
    body = world.enrolment()
    world.add()

    def fill(data):
        row = next(iter(data["items"].values()))
        for number in range(MAX_PASSKEYS - 1):
            data["items"][websafe_encode(number.to_bytes(8, "big"))] = row
        return data

    world.provider._store.update(fill)
    assert len(world.provider.passkeys()) == MAX_PASSKEYS == 50
    with pytest.raises(Refused, match="at most 50 passkeys"):
        world.begin("enrol")
    with pytest.raises(Refused, match="at most 50 passkeys"):
        world.provider.enrol(CTX, body)  # begun while there was room
    assert len(world.provider.passkeys()) == 50


def test_the_same_credential_twice(world) -> None:
    ident = b"one and the same credential"
    world.add(credential_id=ident)
    with pytest.raises(Denied) as refusal:
        world.add(credential_id=ident)
    assert refusal.value.code == "exists"


def test_list_and_forget(world) -> None:
    subject = world.add()
    world.add(PUBLIC)
    rows = world.provider.passkeys()
    assert {row["rp_id"] for row in rows} == {"localhost", "box1.example.com"}
    assert all("public" not in row and len(row["id"]) == 8 for row in rows)
    body = world.assertion(credential_id=websafe_decode(subject.subject))
    world.provider.forget(subject)
    assert [row["rp_id"] for row in world.provider.passkeys()] == ["box1.example.com"]
    assert world.denied(body) == "unknown"
    world.provider.forget(subject)  # once more changes nothing


def test_strangers_at_the_same_address_do_not_push_out_a_step_up(world) -> None:
    world.add()
    asked = world.begin("step_up")
    for _ in range(PER_CLIENT + 1):
        world.begin("login")
    store = world.provider._challenges
    ctx = {"origin": CTX.public_origin, "rp_id": CTX.rp_id}
    assert store.take(asked["attempt"], purpose="step_up", **ctx) is not None
