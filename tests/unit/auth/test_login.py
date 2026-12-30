from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from agentctl_core.auth.audit import Audit
from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.exposure import Enrolled
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.login import LoginService, counted_as
from agentctl_core.auth.pairing import MAX_FAILS, Pairing
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.tailscale import TailscaleProvider
from agentctl_core.auth.types import Availability, Device, Identity, LoginContext, Subject
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.clock import FakeClock, parse
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import Denied, NotFound, RateLimited
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore

CTX = LoginContext(
    public_origin="http://localhost:8790",
    secure=True,
    rp_id="localhost",
    listener="default",
    trust="none",
    client="192.0.2.7",
    user_agent="browser",
)


class Provider:
    def __init__(self, pid: str, kind: str, broken: bool = False) -> None:
        self.id, self.label, self.kind, self.broken = pid, pid.title(), kind, broken

    def available(self, ctx: LoginContext) -> Availability:
        if self.broken:
            raise RuntimeError("boom")
        return Availability(False, "needs a tailnet")


class World:
    def __init__(self) -> None:
        paths, clock = Paths.from_env(), FakeClock()
        self.clock = clock
        self.sessions = SessionStore(paths, clock=clock)
        self.pairing = Pairing(paths, clock=clock)
        self.identities = Identities(paths, clock=clock)
        self.audit = Audit(paths, clock=clock)
        self.service = self.make()

    def make(self, *providers: Any) -> LoginService:
        return LoginService(self.sessions, self.pairing, self.identities, self.audit, providers)


@pytest.fixture
def world() -> World:
    return World()


def login(service: LoginService, provider: str, subject: str, hint: str) -> Device:
    identity = Identity(provider, subject, device_hint=hint)
    service._identities.remember(identity, by="test")
    return service.complete(identity, CTX, provider=provider, name="x")[1]


@pytest.mark.parametrize("role", ["owner", "viewer"])
def test_pair(world, role) -> None:
    code = world.pairing.create(name="phone", role=role).code
    token, device = world.service.pair(code, CTX)
    assert (device.role, device.method, device.name) == (role, "pair", "phone")
    assert device.subject.startswith("pair:") and device.last_address == "192.0.2.7"
    assert world.sessions.lookup(token).id == device.id
    line = world.audit.tail()[-1]
    assert (line["action"], line["result"], line["device"]) == ("pair", "ok", device.id)
    assert code not in str(world.audit.tail()) and token not in str(world.audit.tail())


def test_pair_name_from_the_device(world) -> None:
    code = world.pairing.create().code
    assert world.service.pair(code, CTX, name="tablet")[1].name == "tablet"


def test_a_name_given_with_the_code_wins(world) -> None:
    code = world.pairing.create(name="phone").code
    assert world.service.pair(code, CTX, name="Chrome on Linux")[1].name == "phone"


def test_bad_and_locked_codes_look_the_same(world) -> None:
    errors = []
    world.pairing.create()
    for _ in range(MAX_FAILS + 1):
        with pytest.raises(Denied) as denied:
            world.service.pair("22222222", CTX)
        errors.append((denied.value.code, str(denied.value)))
    assert set(errors) == {("bad_code", "not allowed")}
    lines = world.audit.tail(MAX_FAILS + 10)
    assert [line["code"] for line in lines] == ["bad_code"] * MAX_FAILS + ["locked"]
    assert {line["result"] for line in lines} == {"denied"}
    assert world.sessions.devices() == []


def test_listed_identity_is_the_owner(world) -> None:
    world.identities.add("sso", "iss|42")
    token, device = world.service.complete(
        Identity("sso", "iss|42"), CTX, provider="sso", name="work"
    )
    assert (device.role, device.method, device.subject) == ("owner", "sso", "iss|42")
    assert world.sessions.lookup(token)
    assert world.audit.tail()[-1]["action"] == "login"


@pytest.mark.parametrize(
    "identity",
    [Identity("sso", "iss|43"), Identity("other", "iss|42"), Identity("sso", "")],
)
def test_unlisted_identity(world, identity) -> None:
    world.identities.add("sso", "iss|42")
    with pytest.raises(Denied) as denied:
        world.service.complete(identity, CTX, provider=identity.provider, name="x")
    assert denied.value.code == "not_owner"
    line = world.audit.tail()[-1]
    assert (line["result"], line["code"]) == ("denied", "not_owner")
    assert line["args"]["subject"] == identity.subject
    assert world.sessions.devices() == []


def test_no_provider_may_claim_to_be_pairing(world) -> None:
    world.identities.add("pair", "pair:1")
    with pytest.raises(Denied):
        world.service.complete(Identity("pair", "pair:1"), CTX, provider="pair", name="x")


def test_a_provider_speaks_only_for_itself(world) -> None:
    world.identities.add("sso", "iss|42")
    with pytest.raises(Denied) as denied:
        world.service.complete(Identity("sso", "iss|42"), CTX, provider="other", name="x")
    assert denied.value.code == "not_owner"
    assert world.audit.tail()[-1]["args"]["called"] == "other"
    assert world.sessions.devices() == []


def test_an_identity_blocked_while_it_logs_in_gets_no_session(world, monkeypatch) -> None:
    world.identities.add("net", "u1")
    issue = world.sessions.issue

    def late(*args, **kwargs):
        world.identities.block("net", "node1")
        return issue(*args, **kwargs)

    monkeypatch.setattr(world.sessions, "issue", late)
    with pytest.raises(Denied):
        login(world.service, "net", "u1", "node1")
    assert world.sessions.devices() == []


def test_blocked_hint(world) -> None:
    world.identities.add("net", "u1")
    world.identities.block("net", "node1")
    with pytest.raises(Denied):
        login(world.service, "net", "u1", "node1")
    assert login(world.service, "net", "u1", "node2")


@pytest.mark.parametrize(("kind", "blocks"), [("ambient", True), ("redirect", False), (None, True)])
def test_revoking_an_ambient_device_blocks_it(world, kind, blocks) -> None:
    service = world.make(*([Provider("net", kind)] if kind else []))
    world.identities.add("net", "u1")
    identity = Identity("net", "u1", device_hint="node1")
    device = login(service, "net", "u1", "node1")
    assert service.revoke(device.id)[0].revoked_at
    assert world.identities.match(identity) is not blocks
    world.identities.unblock("net", "node1")
    assert world.identities.match(identity)


def test_revoke_all_keeps_one_and_blocks_the_ambient_rest(world) -> None:
    service = world.make(Provider("net", "ambient"), Provider("sso", "redirect"))
    for provider in ("net", "sso"):
        world.identities.add(provider, "u1")
    kept = login(service, "net", "u1", "node1")
    same_machine = login(service, "net", "u1", "node1")
    others = [login(service, "net", "u1", "node2"), login(service, "sso", "u1", "node3")]
    gone = service.revoke_all(keep=kept.id, reason="lost")
    assert {d.id for d in gone} == {d.id for d in (same_machine, *others)}
    assert {d.revoked_reason for d in gone} == {"lost"}
    assert [d.id for d in world.sessions.devices()] == [kept.id]
    blocked = [(b["provider"], b["device_hint"]) for b in world.identities.list()["blocked"]]
    assert blocked == [("net", "node2")]
    assert [d.id for d in service.revoke_all()] == [kept.id]
    with pytest.raises(Denied):
        login(service, "net", "u1", "node1")


def test_revoke_all_blocks_a_device_that_logs_in_meanwhile(world, monkeypatch) -> None:
    world.identities.add("net", "u1")
    revoke_all = world.sessions.revoke_all

    def late(**kwargs):
        login(world.service, "net", "u1", "node9")
        return revoke_all(**kwargs)

    monkeypatch.setattr(world.sessions, "revoke_all", late)
    assert len(world.service.revoke_all()) == 1
    assert world.identities.list()["blocked"][0]["device_hint"] == "node9"


def test_revoke_without_hint_or_unknown(world) -> None:
    _, device = world.service.pair(world.pairing.create().code, CTX)
    world.service.revoke(device.id)
    assert world.identities.list()["blocked"] == []
    with pytest.raises(NotFound):
        world.service.revoke("00000000")


def test_methods(world) -> None:
    world.pairing.create()
    for _ in range(MAX_FAILS):
        world.pairing.redeem("22222222")
    assert world.pairing.status()["locked"]
    service = world.make(Provider("net", "ambient"), Provider("sso", "redirect", broken=True))
    found = service.methods(CTX)
    assert [m["id"] for m in found] == ["pair", "net", "sso"]
    assert found[0]["ok"] is True, "a locked pairing must not show"
    assert found[1] == {
        "id": "net",
        "label": "Net",
        "kind": "ambient",
        "ok": False,
        "reason": "needs a tailnet",
        "enrolled": False,
        "auto": True,
    }
    assert found[2]["ok"] is False and "boom" not in found[2]["reason"]


@pytest.mark.parametrize("ids", [["pair"], ["net", "net"]])
def test_provider_ids_are_unique(world, ids) -> None:
    with pytest.raises(ValueError, match="taken"):
        world.make(*[Provider(i, "code") for i in ids])


# --- sign-in methods -------------------------------------------------------------------------

PLAIN = dataclasses.replace(CTX, public_origin="http://192.0.2.10:8790", secure=False, rp_id="")


class FakeStepUp:
    """The interface of auth.stepup.StepUp that core uses here."""

    def __init__(self) -> None:
        self.proofs: dict[str, str] = {}
        self.codes = {"ABCD-EFGH"}

    def prove(self, device_id: str, method: str) -> float:
        self.proofs[device_id] = method
        return 1234.0

    def forget(self, device_id: str) -> None:
        self.proofs.pop(device_id, None)

    def redeem(self, code: str) -> bool:
        used = code in self.codes
        self.codes.discard(code)
        return used


class Method(Provider):
    """A provider that believes the body."""

    def __init__(self, pid: str, kind: str = "credential", needs: tuple[str, ...] = ()) -> None:
        super().__init__(pid, kind)
        self.needs = frozenset(needs)
        self.ok = True
        self.calls: list[tuple[str, Any]] = []
        self.rows: list[dict[str, Any]] = []
        self.password: dict[str, Any] = {"set": False, "totp": False}
        self.error: Exception | None = None

    def available(self, ctx: LoginContext) -> Availability:
        return Availability(self.ok, "" if self.ok else "not here")

    def begin(self, ctx: LoginContext, body: Any) -> dict[str, Any]:
        self.calls.append(("begin", dict(body)))
        return {"asked": True}

    def verify(self, ctx: LoginContext, body: Any) -> Identity:
        self.calls.append(("verify", dict(body)))
        if self.error:
            raise self.error
        hint = "node1" if self.kind == "ambient" else None
        return Identity(body.get("as", self.id), body.get("subject", "owner"), device_hint=hint)

    def enrol(self, ctx: LoginContext, body: Any) -> Subject:
        self.calls.append(("enrol", dict(body)))
        return Subject(body.get("as", self.id), body.get("subject", "owner"), "My method")

    def forget(self, subject: Subject) -> None:
        self.calls.append(("forget", subject.subject))

    def passkeys(self) -> list[dict[str, Any]]:
        return self.rows

    def state(self) -> dict[str, Any]:
        return self.password


class Methods(World):
    def __init__(self) -> None:
        super().__init__()
        self.stepup = FakeStepUp()
        self.passkey = Method("passkey", needs=("secure_context",))
        self.password = Method("password", needs=("secure_context",))
        self.net = Method("net", "ambient")
        self.sso = Method("sso", "redirect")
        self.service = LoginService(
            self.sessions,
            self.pairing,
            self.identities,
            self.audit,
            [self.passkey, self.password, self.net, self.sso],
            stepup=self.stepup,
        )

    def sign_in(self, provider: str, ctx: LoginContext = CTX, subject: str = "owner") -> Device:
        self.identities.add(provider, subject)
        if provider == "net":
            self.identities.remember(Identity("net", subject, device_hint="node1"), by="test")
        return self.service.login(provider, ctx, {"subject": subject})[1]

    def lines(self, action: str) -> list[dict[str, Any]]:
        return [line for line in self.audit.tail() if line["action"] == action]


@pytest.fixture
def methods() -> Methods:
    return Methods()


def test_provider_lookup(methods) -> None:
    assert methods.service.provider("net") is methods.net
    for unknown in ("pair", "nothing", ""):
        with pytest.raises(NotFound):
            methods.service.provider(unknown)


def test_begin_says_the_purpose(methods) -> None:
    body = {"purpose": "step_up", "x": 1}
    assert methods.service.begin("passkey", CTX, body, purpose="login") == {"asked": True}
    assert methods.passkey.calls == [("begin", {"purpose": "login", "x": 1})]
    methods.service.begin("passkey", CTX, ["not", "a", "mapping"], purpose="step_up")
    assert methods.passkey.calls[-1] == ("begin", {"purpose": "step_up"})
    with pytest.raises(Denied):
        methods.service.begin("passkey", CTX, {}, purpose="other")


@pytest.mark.parametrize("purpose", ["login", "step_up"])
def test_begin_needs_an_available_method(methods, purpose) -> None:
    methods.passkey.ok = False
    with pytest.raises(Denied) as denied:
        methods.service.begin("passkey", CTX, {}, purpose=purpose)
    assert denied.value.code == "unavailable"
    assert methods.passkey.calls == []


def test_an_enrolment_needs_only_a_secure_page(methods) -> None:
    methods.password.ok = False  # no password is set: that is why one is being enrolled
    assert methods.service.begin("password", CTX, {}, purpose="enrol")
    for call in (
        lambda: methods.service.begin("password", PLAIN, {}, purpose="enrol"),
        lambda: methods.service.enrol("password", PLAIN, {}, by="0a0b0c0d"),
    ):
        with pytest.raises(Denied):
            call()
    assert methods.identities.list()["items"] == []
    assert methods.service.begin("net", PLAIN, {}, purpose="enrol")


def test_login(methods) -> None:
    device = methods.sign_in("password")
    assert (device.role, device.method, device.subject) == ("owner", "password", "owner")
    assert device.name == "password".title()  # an identity without a label
    assert methods.password.calls == [("verify", {"subject": "owner", "purpose": "login"})]


@pytest.mark.parametrize(
    ("provider", "proven"),
    [("passkey", True), ("password", True), ("sso", True), ("net", False)],
)
def test_which_logins_are_a_proof(methods, provider, proven) -> None:
    device = methods.sign_in(provider)
    assert methods.stepup.proofs == ({device.id: provider} if proven else {})


def test_pairing_is_a_proof(methods) -> None:
    device = methods.service.pair(methods.pairing.create().code, CTX)[1]
    assert methods.stepup.proofs == {device.id: "pair"}


@pytest.mark.parametrize(("ctx", "days"), [(CTX, 90), (PLAIN, 1)])
def test_over_plain_http_a_session_lasts_a_day(methods, ctx, days) -> None:
    paired = methods.service.pair(methods.pairing.create().code, ctx)[1]
    signed_in = methods.sign_in("net", ctx)
    for device in (paired, signed_in):
        assert parse(device.expires_at) - parse(device.created) == days * 86400


def test_a_refused_login_is_audited(methods) -> None:
    for error in (Denied("assertion"), RateLimited(30)):
        methods.password.error = error
        with pytest.raises(type(error)):
            methods.service.login("password", CTX, {"password": "open sesame 123"})
    methods.password.ok = False
    with pytest.raises(Denied):
        methods.service.login("password", CTX, {})
    lines = methods.lines("login")
    assert [line["code"] for line in lines] == ["assertion", "rate", "unavailable"]
    assert {line["result"] for line in lines} == {"denied"}
    assert "open sesame" not in str(lines)
    assert methods.sessions.devices() == []


def test_a_login_of_an_unlisted_identity(methods) -> None:
    with pytest.raises(Denied) as denied:
        methods.service.login("sso", CTX, {"subject": "stranger"})
    assert denied.value.code == "not_owner"
    assert methods.stepup.proofs == {}


def test_step_up_by_code(methods) -> None:
    device = methods.sign_in("net")
    assert methods.service.step_up(device, "code", CTX, {"code": "ABCD-EFGH"}) == 1234.0
    assert methods.stepup.proofs == {device.id: "code"}
    for body in ({"code": "ABCD-EFGH"}, {"code": 7}, {}, ["x"]):
        with pytest.raises(Denied) as denied:
            methods.service.step_up(device, "code", CTX, body)
        assert denied.value.code == "bad_code"
    lines = methods.lines("login.step_up")
    assert [(line["result"], line["device"]) for line in lines] == [("denied", device.id)] * 4
    assert "ABCD" not in str(lines)


@pytest.mark.parametrize("method", ["passkey", "password", "sso"])
def test_step_up_by_a_method(methods, method) -> None:
    device = methods.sign_in("net")
    methods.identities.add(method, "owner")
    assert methods.service.step_up(device, method, CTX, {"subject": "owner"}) == 1234.0
    assert methods.stepup.proofs == {device.id: method}
    assert methods.service.provider(method).calls[-1][1]["purpose"] == "step_up"


@pytest.mark.parametrize(
    ("method", "body", "code"),
    [
        ("net", {}, "method"),  # ambient: nobody need be at the keyboard
        ("pair", {}, "method"),
        ("nothing", {}, "method"),
        ("password", {"subject": "stranger"}, "not_owner"),
        ("password", {"as": "passkey"}, "not_owner"),
    ],
)
def test_step_up_refused(methods, method, body, code) -> None:
    device = methods.sign_in("net")
    methods.identities.add("password", "owner")
    methods.identities.add("passkey", "owner")
    with pytest.raises(Denied) as denied:
        methods.service.step_up(device, method, CTX, body)
    assert denied.value.code == code
    assert methods.stepup.proofs == {}


def test_step_up_needs_an_owner_an_available_method_and_a_store(methods, world) -> None:
    device = methods.sign_in("net")
    viewer = methods.service.pair(methods.pairing.create(role="viewer").code, CTX)[1]
    methods.stepup.proofs.clear()
    with pytest.raises(Denied):
        methods.service.step_up(viewer, "code", CTX, {"code": "ABCD-EFGH"})
    methods.identities.add("password", "owner")
    methods.password.ok = False
    with pytest.raises(Denied):
        methods.service.step_up(device, "password", CTX, {})
    with pytest.raises(Denied):
        world.service.step_up(device, "code", CTX, {"code": "ABCD-EFGH"})
    assert methods.stepup.proofs == {}
    assert methods.stepup.codes == {"ABCD-EFGH"}, "a viewer must not use the code up"


def test_step_up_methods(methods) -> None:
    offered = methods.service.step_up_methods
    assert offered(CTX) == ["code"]
    methods.passkey.rows = [{"rp_id": "box1.example.com"}]
    assert offered(CTX) == ["code"]
    methods.passkey.rows.append({"rp_id": "localhost"})
    methods.password.password = {"set": True}
    assert offered(CTX) == ["passkey", "password", "code"]
    methods.passkey.ok = False
    assert offered(CTX) == ["password", "code"]
    methods.password.ok = False
    assert offered(CTX) == ["code"]


def test_enrol_lists_the_subject(methods) -> None:
    subject = methods.service.enrol("passkey", CTX, {"subject": "cred1"}, by="0a0b0c0d")
    assert subject == Subject("passkey", "cred1", "My method")
    (item,) = methods.identities.list()["items"]
    assert (item["provider"], item["subject"], item["label"], item["by"]) == (
        "passkey",
        "cred1",
        "My method",
        "0a0b0c0d",
    )
    (line,) = methods.lines("login.enrol")
    assert (line["result"], line["device"], line["surface"]) == ("ok", "0a0b0c0d", "web")


@pytest.mark.parametrize("body", [{"as": "net"}, {"subject": ""}])
def test_enrol_refuses_a_provider_naming_another(methods, body) -> None:
    with pytest.raises(Denied):
        methods.service.enrol("passkey", CTX, body, by="x")
    assert methods.identities.list()["items"] == []


def test_remove(methods) -> None:
    kept = methods.sign_in("passkey", subject="cred1")
    gone = methods.sign_in("passkey", subject="cred1")
    other = methods.sign_in("passkey", subject="cred2")
    removed = methods.service.remove("passkey", "cred1", keep=kept.id, by="cli")
    assert [d.id for d in removed] == [gone.id]
    assert removed[0].revoked_reason == "method_removed"
    assert {d.id for d in methods.sessions.devices()} == {kept.id, other.id}
    assert [i["subject"] for i in methods.identities.list()["items"]] == ["cred2"]
    assert ("forget", "cred1") in methods.passkey.calls
    assert set(methods.stepup.proofs) == {kept.id, other.id}
    assert methods.identities.list()["blocked"] == []
    (line,) = methods.lines("login.remove")
    assert (line["surface"], line["device"], line["args"]["signed_out"]) == ("cli", None, 1)


def test_removing_the_password_signs_out_every_password_device(methods) -> None:
    methods.sign_in("password")
    methods.sign_in("password")
    other = methods.sign_in("passkey")
    assert len(methods.service.remove("password", "anything", by="0a0b0c0d")) == 2
    assert [d.id for d in methods.sessions.devices()] == [other.id]
    assert ("forget", "owner") in methods.password.calls
    assert [i["provider"] for i in methods.identities.list()["items"]] == ["passkey"]


def test_the_listing_goes_before_the_credential(methods, monkeypatch) -> None:
    device = methods.sign_in("passkey", subject="cred1")

    def forget(subject: Subject) -> None:
        assert not methods.identities.match(Identity("passkey", "cred1"))
        raise OSError("disk full")

    monkeypatch.setattr(methods.passkey, "forget", forget)
    with pytest.raises(OSError, match="disk full"):
        methods.service.remove("passkey", "cred1", by="cli")
    with pytest.raises(Denied):
        methods.service.login("passkey", CTX, {"subject": "cred1"})
    assert [d.id for d in methods.sessions.devices()] == [device.id]
    monkeypatch.undo()  # once more, and it is all gone
    assert [d.id for d in methods.service.remove("passkey", "cred1", by="cli")] == [device.id]


def test_remove_of_a_method_that_is_gone(methods) -> None:
    methods.identities.add("old-plugin", "alice")
    who = Identity("old-plugin", "alice")
    methods.sessions.issue(who, name="x", role="owner", method="old-plugin")
    assert len(methods.service.remove("old-plugin", "alice", by="cli")) == 1
    assert methods.identities.list()["items"] == []
    with pytest.raises(NotFound):
        methods.service.remove("old-plugin", "alice", by="cli")


def test_what_is_enrolled(methods) -> None:
    assert methods.service.enrolled() == Enrolled()
    methods.passkey.rows = [{"rp_id": "localhost"}, {"rp_id": "localhost"}]
    methods.password.password = {"set": True, "totp": True}
    for provider, subject in (("net", "a"), ("net", "b"), ("sso", "c"), ("gone", "d")):
        methods.identities.add(provider, subject)
    methods.identities.add("password", "owner")
    methods.service.pair(methods.pairing.create().code, CTX)
    methods.service.pair(methods.pairing.create(role="viewer").code, CTX)
    short = methods.service.pair(methods.pairing.create().code, PLAIN)[1]
    assert methods.service.enrolled() == Enrolled(
        passkey_rp_ids=("localhost", "localhost"),
        password=True,
        totp=True,
        identities=2,
        sso=1,
        owner_devices=2,
    )
    methods.clock.advance(86400)
    assert methods.service.enrolled().owner_devices == 1
    assert short.id not in [d.id for d in methods.sessions.devices()]


def test_methods_say_what_is_enrolled(methods) -> None:
    def found(**how: Any) -> dict[str, dict[str, Any]]:
        return {m["id"]: m for m in methods.service.methods(CTX, **how)}

    first = found()
    assert [first[i]["enrolled"] for i in first] == [True, False, False, False, False]
    assert first["password"]["totp"] is False and first["net"]["auto"] is True
    assert "auto" not in first["sso"] and "totp" not in first["passkey"]
    methods.passkey.rows = [{"rp_id": "box1.example.com"}]
    assert found()["passkey"]["enrolled"] is False, "a passkey of another name"
    methods.passkey.rows = [{"rp_id": "localhost"}]
    methods.password.password = {"set": True, "totp": True}
    methods.identities.add("sso", "c")
    after = found(signed_out=True)
    assert [after[i]["enrolled"] for i in after] == [True, True, True, False, True]
    assert after["password"]["totp"] is True and after["net"]["auto"] is False


def test_logout_never_blocks_and_revoke_does(methods) -> None:
    first = methods.sign_in("net")
    assert methods.service.logout(first.id).revoked_reason == "logout"
    assert methods.identities.list()["blocked"] == []
    assert methods.stepup.proofs == {}
    second = methods.sign_in("passkey")
    third = methods.sign_in("net")
    methods.service.revoke(second.id)
    assert methods.stepup.proofs == {}
    methods.service.revoke(third.id)
    (blocked,) = methods.identities.list()["blocked"]
    assert (blocked["device_hint"], blocked["label"]) == ("node1", third.name)


def test_revoking_forgets_the_proofs(methods) -> None:
    kept, gone = methods.sign_in("passkey"), methods.sign_in("sso")
    methods.service.revoke_all(keep=kept.id)
    assert set(methods.stepup.proofs) == {kept.id}
    assert gone.id not in methods.stepup.proofs


# --- what core.auth contributes --------------------------------------------------------------


def test_the_built_in_methods(monkeypatch, tmp_path) -> None:
    paths = Paths.from_env()
    paths.ensure()
    data = Config({"web": {"tailscale": {"bin": "/from/config"}}})
    store = JsonStore(paths.state_dir / "settings.json")
    store.write({"items": {"core": {"web": {"tailscale": {"bin": "/from/settings"}}}}})
    found = boot([CorePoints(), Auth()], paths=paths, config=data, surface="web")
    providers = list(found.points.items("core.login_providers"))
    assert [p.id for p in providers] == ["passkey", "password", "tailscale"]
    assert [type(p).__name__ for p in providers] == [
        "PasskeyProvider",
        "PasswordProvider",
        "TailscaleProvider",
    ]
    assert providers[2]._client()._bin == "/from/config"
    (settings,) = found.points.items("core.settings")
    step_up = settings.schema["properties"]["web.session.step_up_s"]
    assert (step_up["type"], step_up["minimum"], step_up["default"], step_up["x-restart"]) == (
        "number",
        60,
        600.0,
        True,
    )


def test_the_audit_masks_login_secrets(world) -> None:
    secrets = ["password", "otp", "code", "recovery", "secret", "credential", "attempt"]
    world.audit.write("login.enrol", result="ok", args={k: f"hush-{k}" for k in secrets})
    assert "hush" not in str(world.audit.tail())


def test_revoking_another_device_spares_the_callers_own_machine(world) -> None:
    service = world.make(Provider("net", "ambient"))
    world.identities.add("net", "u1")
    me = login(service, "net", "u1", "node1")
    same_machine, other = login(service, "net", "u1", "node1"), login(service, "net", "u1", "node2")
    service.revoke(same_machine.id, keep=me.id)
    service.revoke(other.id, keep=me.id)
    blocked = [b["device_hint"] for b in world.identities.list()["blocked"]]
    assert blocked == ["node2"]


@pytest.mark.parametrize(("provider", "named"), [("password", "Chrome on Linux"), ("net", "Net")])
def test_a_login_takes_the_browsers_name_unless_ambient(methods, provider, named) -> None:
    methods.identities.add(provider, "owner")
    methods.identities.remember(Identity("net", "owner", device_hint="node1"), by="test")
    body = {"subject": "owner", "name": " Chrome on\nLinux "}
    device = methods.service.login(provider, CTX, body)[1]
    assert device.name == named
    assert "name" not in getattr(methods, provider).calls[-1][1]  # the provider is not told


def test_a_machine_is_known_for_one_user_and_goes_with_the_listing(world) -> None:
    alice, bob = (Identity("net", user, device_hint="node1") for user in ("alice", "bob"))
    world.identities.add("net", "alice")
    world.identities.remember(alice, by="pair")
    assert world.identities.knows(alice) and not world.identities.knows(bob)
    assert not world.identities.knows(Identity("net", "alice"))
    world.identities.remove("net", "alice")
    world.identities.add("net", "alice")
    assert not world.identities.knows(alice)


def test_a_provider_that_names_no_machine_is_never_remembered(world) -> None:
    service = world.make(Provider("net", "ambient"))
    world.identities.add("net", "u1")
    with pytest.raises(Denied) as denied:
        service.complete(Identity("net", "u1"), CTX, provider="net", name="x")
    assert denied.value.code == "new_machine"


def test_a_broken_ambient_method_does_not_spoil_a_code_from_the_host(methods) -> None:
    methods.identities.add("net", "owner")
    methods.net.error = RuntimeError("boom")
    code = methods.pairing.create().code
    assert methods.service.pair(code, CTX, confirm_machine=True)[1].method == "pair"


@pytest.mark.parametrize("named", ["", "phone"])
def test_a_confirmed_machine_is_named_by_the_code_or_the_method(methods, named) -> None:
    methods.identities.add("net", "owner")
    code = methods.pairing.create(name=named).code
    device = methods.service.pair(code, CTX, name="Chrome", confirm_machine=True)[1]
    assert (device.method, device.name) == ("net", named or "net")
    assert methods.stepup.proofs == {device.id: "pair"}


class SsoProvider(Method):
    """An ambient provider with single sign-on in front, such as a proxy login."""

    def __init__(self, pid: str, sso: object = True) -> None:
        super().__init__(pid, "ambient")
        self.sso = sso


@pytest.mark.parametrize(
    ("provider", "counted"),
    [
        (Provider("a", "redirect"), "sso"),
        (SsoProvider("b"), "sso"),
        (Provider("c", "ambient"), "identities"),
        (SsoProvider("d", sso=False), "identities"),
        (SsoProvider("e", sso="yes"), "identities"),  # only True itself
        (Provider("f", "credential"), None),
        (TailscaleProvider, "identities"),
    ],
)
def test_what_a_listed_identity_counts_as(provider, counted) -> None:
    assert counted_as(provider) == counted


def test_tailscale_never_sets_sso() -> None:
    assert getattr(TailscaleProvider, "sso", False) is False


def test_a_listed_identity_of_an_sso_provider_counts_as_sso(world) -> None:
    proxy, plain = SsoProvider("proxy"), SsoProvider("plain", sso=False)
    service = world.make(proxy, plain, Provider("tailscale", "ambient"))
    assert service.enrolled() == Enrolled()
    with pytest.raises(Denied):  # an unlisted identity gets no session and counts nothing
        login(service, "proxy", "bob", "node1")
    world.identities.add("gone-proxy", "alice")  # a disabled plugin's provider is not registered
    assert service.enrolled() == Enrolled()
    world.identities.add("proxy", "alice")
    world.identities.add("plain", "alice")
    world.identities.add("tailscale", "123")
    assert service.enrolled() == Enrolled(identities=2, sso=1)


def test_sso_is_no_proof_and_its_revoked_devices_stay_blocked(methods) -> None:
    proxy = SsoProvider("proxy")
    service = LoginService(
        methods.sessions,
        methods.pairing,
        methods.identities,
        methods.audit,
        [proxy],
        stepup=methods.stepup,
    )
    methods.identities.add("proxy", "owner")
    methods.identities.remember(Identity("proxy", "owner", device_hint="node1"), by="pair")
    device = service.login("proxy", CTX, {"subject": "owner"})[1]
    assert methods.stepup.proofs == {}
    service.revoke(device.id)
    blocked = [(b["provider"], b["device_hint"]) for b in methods.identities.list()["blocked"]]
    assert blocked == [("proxy", "node1")]
