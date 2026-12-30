"""`actl web login`, with stand-ins for what other modules decide: the exposure rules, the login
service, the step-up codes. tests/integration/exposure/test_login_cli.py runs it all for real."""

import argparse
import hashlib
import io
import json
import os
from types import SimpleNamespace

import pytest

from agentctl_core.auth import exposure, totp
from agentctl_core.auth import password as password_module
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.login import counted_as
from agentctl_core.auth.password import PasswordProvider
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.tailscale import TailscaleError
from agentctl_core.auth.types import Device, Identity, Subject
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Actor
from agentctl_core.web import logincmd

GOOD = "violet kettle harbour 7"
OTHER = "amber lantern meadow 9"


class Passkeys:
    id, label, kind = "passkey", "Passkey", "credential"

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def passkeys(self) -> list[dict]:
        return list(self.rows)


class Tailscale:
    id, label, kind = "tailscale", "Tailscale", "ambient"
    fails = False

    def me(self) -> Subject:
        if self.fails:
            raise TailscaleError("not_found")
        return Subject("tailscale", "123456789", "alice@example.com")


class Sso:
    id, label, kind = "sample-sso", "Sample", "redirect"


class Proxy:
    """A proxy login: ambient, with single sign-on in front."""

    id, label, kind = "sample-proxy", "Proxy", "ambient"

    def __init__(self, sso: bool) -> None:
        self.sso = sso


class Service:
    """What logincmd asks of the login service."""

    world: "World"

    def __init__(self, sessions, pairing, identities, audit, providers=(), *, stepup=None):
        self.sessions, self.identities = sessions, identities

    def forget_machine(self, provider_id, device_hint, *, keep=None, by) -> list[Device]:
        if not self.identities.forget_machine(provider_id, device_hint):
            raise NotFound("no such machine")
        return []

    def enrolled(self) -> exposure.Enrolled:
        state = self.world.password.state()
        counts = {p.id: counted_as(p) for p in self.world.providers}
        listed = [counts.get(e["provider"]) for e in self.identities.list()["items"]]
        return exposure.Enrolled(
            passkey_rp_ids=tuple(r["rp_id"] for r in self.world.passkeys.rows),
            password=state["set"],
            totp=state["totp"],
            identities=listed.count("identities"),
            sso=listed.count("sso"),
            owner_devices=sum(d.role == "owner" for d in self.sessions.devices()),
        )

    def remove(self, provider_id, subject, *, keep=None, by) -> list[Device]:
        if provider_id == "password":
            self.world.password.forget(Subject("password", "owner"))
        rows = self.world.passkeys.rows
        rows[:] = [r for r in rows if r["subject"] != subject]
        self.identities.remove(provider_id, subject)
        wanted = None if provider_id == "password" else subject
        return self.revoke_method(provider_id, wanted)

    def revoke_method(self, method, subject=None, *, keep=None) -> list[Device]:
        return self.sessions.revoke_where(method=method, subject=subject, keep=keep)


class Codes:
    def __init__(self, paths, *, clock=None, window=600.0) -> None:
        self.forgotten: list[str] = []

    def new_code(self):
        return "ABCD-EFGH", 1_900_000_300.0

    def forget(self, device_id: str) -> None:
        self.forgotten.append(device_id)


def _fits(plan: exposure.Plan, have: exposure.Enrolled) -> bool:
    host = plan.public_url.partition("://")[2]
    passkey = host in have.passkey_rp_ids
    if plan.cls == "public":
        return passkey or (have.password and have.totp) or have.sso > 0
    if plan.cls == "local":
        return True
    return passkey or have.identities > 0 or have.sso > 0 or have.owner_devices > 0


def _check(plan, have) -> list[exposure.Problem]:
    fix = "actl web login add password --totp\nor add a passkey"
    return [] if _fits(plan, have) else [exposure.Problem("no_method", "none", fix)]


def _plan(cls: str, url: str = "") -> exposure.Plan:
    spec = exposure.ListenSpec("127.0.0.1:8790", "tcp", "127.0.0.1", 8790)
    return exposure.Plan((spec,), url, cls, cls, False, ())


class Stdin(io.StringIO):
    tty = False

    def isatty(self) -> bool:
        return self.tty


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class World:
    def __init__(self, monkeypatch) -> None:
        self.paths = Paths.from_env()
        self.paths.ensure()
        self.clock = FakeClock()
        self.monkeypatch = monkeypatch
        self.password = PasswordProvider(self.paths, self.clock)
        self.passkeys, self.tailscale, self.sso = Passkeys(), Tailscale(), Sso()
        self.providers = [self.passkeys, self.password, self.tailscale, self.sso]
        self.plan = _plan("local")
        self.sessions = SessionStore(self.paths, clock=self.clock)
        self.identities = Identities(self.paths, clock=self.clock)
        self.output = ""

    def booted(self):
        items = {"core.login_providers": self.providers}
        points = SimpleNamespace(items=items.__getitem__)
        return SimpleNamespace(paths=self.paths, config={}, clock=self.clock, points=points)

    def run(self, *argv: str, stdin: str = "", tty: bool = False, out=None) -> int:
        stream = Stdin(stdin)
        stream.tty = tty
        self.monkeypatch.setattr("sys.stdin", stream)
        parser = argparse.ArgumentParser(prog="actl web")
        logincmd.configure(parser.add_subparsers(dest="web_command"))
        args = parser.parse_args(["login", *argv])
        args.booted = self.booted()
        out = out if out is not None else io.StringIO()
        try:
            return logincmd.run(args, out)
        finally:
            self.output = out.getvalue()

    def json(self, *argv: str, stdin: str = "") -> dict:
        assert self.run(*argv, "--json", stdin=stdin) == 0
        return json.loads(self.output)

    def device(self, method: str, subject: str, hint: str | None = None) -> str:
        identity = Identity(method, subject, device_hint=hint)
        return self.sessions.issue(identity, name="phone", role="owner", method=method)[1].id

    def password_on(self, second: bool = False) -> None:
        secret = totp.new_secret()
        code = totp.at(secret, int(self.clock.now() // 30))
        self.password.set_password(GOOD, totp=secret if second else "off", otp=code)
        self.identities.add("password", "owner")

    def audit(self, action: str) -> list[dict]:
        return [e for e in Audit(self.paths).tail() if e["action"] == action]


def _revoke_where(self, *, method, subject=None, keep=None, reason="method_removed"):
    return [
        self.revoke(d.id, reason=reason)
        for d in self.devices()
        if d.method == method and subject in (None, d.subject) and d.id != keep
    ]


@pytest.fixture
def world(monkeypatch) -> World:
    made = World(monkeypatch)

    def cheap(word: str, salt: bytes) -> bytes:
        return hashlib.sha256(salt + word.encode()).digest()

    Service.world = made
    monkeypatch.setattr(password_module, "_derive", cheap)
    monkeypatch.setattr(logincmd, "LoginService", Service)
    monkeypatch.setattr(logincmd, "StepUp", Codes)
    monkeypatch.setattr(logincmd.exposure, "check", _check)
    monkeypatch.setattr(logincmd.runtime, "plan_for", lambda config: made.plan, raising=False)
    monkeypatch.setattr(SessionStore, "revoke_where", _revoke_where)
    monkeypatch.setattr(logincmd.rails, "cli_actor", lambda: Actor("cli", human=True))
    return made


CHANGES = (
    ["add", "password", "--password-stdin"],
    ["add", "totp"],
    ["add", "tailscale", "--me"],
    ["add", "identity", "sample-sso", "x"],
    ["remove", "password"],
    ["remove", "totp"],
    ["remove", "passkey", "0"],
    ["remove", "tailscale", "1"],
    ["remove", "identity", "sample-sso", "x"],
    ["recovery"],
    ["unblock", "--all"],
    ["code"],
    ["try", "sample-sso"],
)


@pytest.mark.parametrize("argv", CHANGES, ids=" ".join)
def test_an_agent_can_change_nothing(world, monkeypatch, argv) -> None:
    world.password_on(second=True)
    before = (world.paths.auth_dir / "password.json").read_text()
    agent = Actor("cli", human=False, agent="box1/claude-x")
    monkeypatch.setattr(logincmd.rails, "cli_actor", lambda: agent)
    with pytest.raises(Refused) as refused:
        world.run(*argv, stdin=OTHER + "\n")
    assert refused.value.code == "inside_agent"
    assert str(refused.value) == "an agent cannot do this; ask the person"
    assert (world.paths.auth_dir / "password.json").read_text() == before
    line = world.audit(f"login.{argv[0]}")[-1]
    assert (line["result"], line["code"]) == ("denied", "inside_agent")


def test_login_alone_lists(world, monkeypatch) -> None:
    monkeypatch.setattr(logincmd.rails, "cli_actor", lambda: Actor("cli", agent="unknown"))
    assert world.run() == 0
    assert world.output.startswith("Exposure:")


def test_an_agent_may_list(world, monkeypatch) -> None:
    agent = Actor("cli", human=False, agent="box1/claude-x")
    monkeypatch.setattr(logincmd.rails, "cli_actor", lambda: agent)
    assert world.run("list") == 0


def test_the_password_is_never_an_argument(world) -> None:
    for argv in (["add", "password", GOOD], ["add", "password", "--password", GOOD]):
        with pytest.raises(SystemExit):
            world.run(*argv)


def test_add_password_from_standard_input(world) -> None:
    assert world.run("add", "password", "--password-stdin", stdin=GOOD + "\r\n") == 0
    assert world.output.startswith("Password is on.\n")
    assert "actl web login add totp" in world.output
    assert world.password.state()["set"]
    assert [e["subject"] for e in world.identities.list()["items"]] == ["owner"]
    assert world.audit("login.add")[-1]["args"]["method"] == "password"
    assert GOOD not in (world.paths.auth_dir / "audit.jsonl").read_text()


def test_without_a_terminal_the_password_needs_the_flag(world) -> None:
    with pytest.raises(Refused, match="--password-stdin"):
        world.run("add", "password", stdin=GOOD + "\n")
    assert not world.password.state()["set"]


def test_on_a_terminal_the_password_is_asked_twice(world, monkeypatch) -> None:
    prompts: list[str] = []
    answers = iter([GOOD, OTHER, GOOD, GOOD])

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(logincmd.getpass, "getpass", ask)
    with pytest.raises(Refused, match="The two passwords differ") as refused:
        world.run("add", "password", tty=True)
    assert refused.value.code == "bad_request" and not world.password.state()["set"]
    assert world.run("add", "password", tty=True) == 0
    assert prompts == ["New password: ", "Repeat it: "] * 2
    assert GOOD not in world.output


def test_an_empty_or_weak_password_changes_nothing(world) -> None:
    for word in ("", "short\n", "password1234\n", "x" * 9000 + "\n"):
        with pytest.raises(Refused):
            world.run("add", "password", "--password-stdin", stdin=word)
    assert not world.password.state()["set"]


def test_replacing_needs_a_yes_and_signs_password_devices_out(world) -> None:
    world.password_on()
    mine, other = world.device("password", "owner"), world.device("pair", "pair:x")
    with pytest.raises(Refused, match="--yes"):
        world.run("add", "password", "--password-stdin", stdin=OTHER + "\n")
    with pytest.raises(Refused, match="nothing changed"):
        world.run("add", "password", stdin="n\n", tty=True)
    argv = ["add", "password", "--password-stdin", "--yes"]
    assert world.run(*argv, stdin=OTHER + "\n") == 0
    assert "1 devices that signed in with the old password were signed out." in world.output
    left = [d.id for d in world.sessions.devices()]
    assert left == [other] and mine not in left


class Phone(io.StringIO):
    """Standard input of a person who reads the secret and types the app's code."""

    def __init__(self, world: World, out: io.StringIO, wrong: int = 0) -> None:
        super().__init__()
        self.world, self.out, self.wrong = world, out, wrong

    def isatty(self) -> bool:
        return False

    def readline(self, limit: int = -1) -> str:
        if "Code from the app: " not in self.out.getvalue():
            return GOOD + "\n"
        if self.wrong:
            self.wrong -= 1
            return "000000x\n"
        secret = self.out.getvalue().split("type the secret: ")[-1].split("\n")[0]
        secret = secret.replace(" ", "")
        return totp.at(secret, int(self.world.clock.now() // 30)) + "\n"


def _with_phone(world, monkeypatch, *argv: str, wrong: int = 0, out=None) -> str:
    out = out or io.StringIO()
    parser = argparse.ArgumentParser()
    logincmd.configure(parser.add_subparsers())
    args = parser.parse_args(["login", *argv])
    args.booted = world.booted()
    monkeypatch.setattr("sys.stdin", Phone(world, out, wrong))
    try:
        assert logincmd.run(args, out) == 0
    finally:
        world.output = out.getvalue()
    return out.getvalue()


def test_add_password_with_an_authenticator_code(world, monkeypatch) -> None:
    text = _with_phone(world, monkeypatch, "add", "password", "--totp", "--password-stdin", wrong=2)
    assert "Password and authenticator code are on." in text
    assert text.count("That code is not right.") == 2
    codes = text.split("shown only now):\n")[1].split()
    assert len(codes) == 10 and world.password.state()["recovery_left"] == 10
    assert "█" not in text, "a QR code is drawn on a terminal only"


def test_a_terminal_gets_the_qr_code(world, monkeypatch) -> None:
    argv = ("add", "password", "--totp", "--password-stdin")
    assert "█" in _with_phone(world, monkeypatch, *argv, out=Terminal())


def test_three_wrong_codes_change_nothing(world, monkeypatch) -> None:
    with pytest.raises(Refused, match="nothing changed") as refused:
        _with_phone(world, monkeypatch, "add", "password", "--totp", "--password-stdin", wrong=3)
    assert refused.value.code == "confirm_required"  # exit 3
    assert not world.password.state()["set"] and not world.identities.list()["items"]


def test_add_totp(world, monkeypatch) -> None:
    with pytest.raises(Refused, match="set a password first"):
        world.run("add", "totp")
    world.password_on()
    assert "Authenticator code is on." in _with_phone(world, monkeypatch, "add", "totp")
    assert world.password.state()["totp"]
    assert world.run("add", "password", "--password-stdin", "--yes", stdin=OTHER + "\n") == 0
    assert world.password.state()["totp"], "a new password keeps the code"


def test_add_tailscale_and_identities(world) -> None:
    assert world.json("add", "tailscale", "--me") == {"subject": "123456789"}
    assert world.run("add", "tailscale", "42", "--label", "bob\x1b[2J") == 0
    assert world.run("add", "identity", "sample-sso", "https://idp.example.com alice") == 0
    found = {(e["provider"], e["subject"]): e["label"] for e in world.identities.list()["items"]}
    assert found[("tailscale", "123456789")] == "alice@example.com"
    assert found[("tailscale", "42")] == "bob [2J"
    assert ("sample-sso", "https://idp.example.com alice") in found


@pytest.mark.parametrize(
    "argv",
    [
        ["add", "tailscale", "alice@example.com"],
        ["add", "identity", "tailscale", "alice"],
        ["add", "identity", "pair", "pair:x"],
        ["add", "identity", "password", "owner"],
        ["add", "identity", "passkey", "AAAA"],
        ["add", "identity", "sample-sso", ""],
        ["add", "identity", "sample-sso", "a\nb"],
        ["add", "identity", "sample-sso", "x" * 600],
        ["add", "identity", "nobody", "x"],
    ],
    ids=lambda a: " ".join(a)[:40],
)
def test_identities_that_cannot_be_listed(world, argv) -> None:
    with pytest.raises((Refused, NotFound)):
        world.run(*argv)
    assert world.identities.list()["items"] == []


def test_a_tailscale_that_cannot_be_asked(world) -> None:
    world.tailscale.fails = True
    with pytest.raises(Refused, match="not_found"):
        world.run("add", "tailscale", "--me")


def test_the_last_method_of_a_public_server_stays(world) -> None:
    world.password_on(second=True)
    world.plan = _plan("public", "https://agents.example.com")
    for what in ("password", "totp"):
        with pytest.raises(Refused) as refused:
            world.run("remove", what)
        assert refused.value.code == "last_method"
        assert str(refused.value) == (
            "refusing: this is the last sign-in method that the internet accepts; add another"
            " first (actl web login add password --totp or add a passkey)"
        )
    assert world.password.state()["totp"]
    world.plan = _plan("local")
    assert world.run("remove", "totp") == 0
    assert world.run("remove", "password") == 0
    assert not world.password.state()["set"]


@pytest.mark.parametrize("sso", [True, False])
def test_a_proxy_login_with_sso_is_a_method_of_a_public_server(world, sso: bool) -> None:
    world.providers.append(Proxy(sso))
    world.identities.add("sample-proxy", "alice")
    world.plan = _plan("public", "https://agents.example.com")
    if sso:  # the only method that fits stays
        with pytest.raises(Refused) as refused:
            world.run("remove", "identity", "sample-proxy", "alice")
        assert refused.value.code == "last_method"
    else:  # it never counted: the server had no method before either
        assert world.run("remove", "identity", "sample-proxy", "alice") == 0


def test_tailscale_never_counts_as_single_sign_on(world) -> None:
    world.identities.add("tailscale", "1")
    world.plan = _plan("public", "https://agents.example.com")
    assert world.run("remove", "tailscale", "1") == 0  # it was no method of a public server


def test_another_method_that_counts_allows_the_removal(world) -> None:
    world.password_on(second=True)
    world.passkeys.rows = [{"id": "3f2a9c1d", "subject": "AAAA", "rp_id": "agents.example.com"}]
    world.plan = _plan("public", "https://agents.example.com")
    assert world.run("remove", "password") == 0
    with pytest.raises(Refused, match="last sign-in method"):
        world.run("remove", "passkey", "3f2a9c1d")
    assert world.passkeys.rows


def test_a_passkey_of_another_name_does_not_count(world) -> None:
    world.password_on(second=True)
    world.passkeys.rows = [{"id": "3f2a9c1d", "subject": "AAAA", "rp_id": "localhost"}]
    world.plan = _plan("public", "https://agents.example.com")
    with pytest.raises(Refused, match="last sign-in method"):
        world.run("remove", "password")
    assert world.run("remove", "passkey", "3f2a9c1d") == 0


def test_the_devices_a_removal_signs_out_do_not_count(world) -> None:
    world.identities.add("tailscale", "1")
    world.device("tailscale", "1", "node1")
    world.plan = _plan("tailnet")
    with pytest.raises(Refused, match="your tailnet"):
        world.run("remove", "tailscale", "1")
    world.device("pair", "pair:x")  # a device that stays is a way in
    assert world.json("remove", "tailscale", "1")["removed"] is True
    assert [d.method for d in world.sessions.devices()] == ["pair"]


def test_a_running_server_is_not_hidden_by_an_edited_config(world) -> None:
    world.password_on(second=True)
    state = JsonStore(world.paths.state_dir / "web.json")
    state.write({"pid": os.getpid(), "exposure": "public", "public_url": ""})
    with pytest.raises(Refused, match="the internet"):
        world.run("remove", "password")
    # the URL of the running server decides which passkey fits, not the edited one
    world.passkeys.rows = [{"id": "1", "subject": "AAAA", "rp_id": "new.example.com"}]
    world.plan = _plan("public", "https://new.example.com")
    state.write({"pid": os.getpid(), "exposure": "public", "public_url": "https://old.example.com"})
    with pytest.raises(Refused, match="last sign-in method"):
        world.run("remove", "password")


@pytest.mark.parametrize("pid", [None, -1, 0, "1", 2**22 + 1])
def test_a_report_without_a_live_server_is_ignored(world, pid) -> None:
    world.password_on(second=True)
    store = JsonStore(world.paths.state_dir / "web.json")
    store.write({"pid": pid, "exposure": "public", "public_url": ""})
    assert world.run("remove", "password") == 0


@pytest.mark.parametrize(
    "argv",
    [
        ["remove", "password"],
        ["remove", "totp"],
        ["remove", "passkey", "3f2a9c1d"],
        ["remove", "tailscale", "5"],
        ["remove", "identity", "sample-sso", "x"],
        ["remove", "identity", "password", "owner"],
    ],
    ids=" ".join,
)
def test_removing_what_is_not_there(world, argv) -> None:
    with pytest.raises(NotFound):
        world.run(*argv)


def test_an_identity_of_a_plugin_that_is_gone_can_be_removed(world) -> None:
    world.identities.add("gone-sso", "x")
    world.device("gone-sso", "x")
    found = world.json("remove", "identity", "gone-sso", "x")
    assert len(found["signed_out"]) == 1
    assert not world.identities.list()["items"] and not world.sessions.devices()


def test_recovery(world) -> None:
    world.password_on()
    with pytest.raises(Refused, match="not on"):
        world.run("recovery")
    world.password_on(second=True)
    codes = world.json("recovery")["recovery"]
    assert len(codes) == 10
    assert codes[0] not in (world.paths.auth_dir / "audit.jsonl").read_text()


def test_forget_a_machine(world) -> None:
    machine = Identity("tailscale", "123456789", device_hint="node1", label="alice on phone")
    world.identities.add("tailscale", "123456789")
    world.identities.remember(machine, by="pair")
    assert world.run("list") == 0
    assert "  tailscale  node1  alice on phone" in world.output
    assert world.json("forget", "tailscale", "node1") == {"forgotten": True, "signed_out": []}
    assert not world.identities.knows(machine)
    with pytest.raises(NotFound):
        world.run("forget", "tailscale", "node1")


def test_unblock(world) -> None:
    world.identities.block("tailscale", "node1")
    world.identities.block("tailscale", "node2")
    for argv in ([], ["tailscale"], ["tailscale", "node1", "--all"]):
        with pytest.raises(Refused):
            world.run("unblock", *argv)
    with pytest.raises(NotFound):
        world.run("unblock", "tailscale", "node9")
    assert world.json("unblock", "tailscale", "node1") == {"unblocked": 1}
    assert world.json("unblock", "--all") == {"unblocked": 1}
    assert world.identities.list()["blocked"] == []


def test_code(world) -> None:
    assert world.run("code") == 0
    assert world.output == (
        "Code: ABCD-EFGH   (works once in the next 5 minutes, on any of your signed-in devices)\n"
    )
    assert world.json("code") == {"code": "ABCD-EFGH", "expires_at": 1_900_000_300.0}
    assert "ABCD" not in (world.paths.auth_dir / "audit.jsonl").read_text()


def test_list(world) -> None:
    world.password_on(second=True)
    world.passkeys.rows = [
        {
            "id": "3f2a9c1d",
            "subject": "AAAA",
            "label": "Phone\x1b]0;",
            "rp_id": "agents.example.com",
            "created": "2030-01-01T10:00:00+00:00",
            "last_used": None,
        }
    ]
    world.identities.add("passkey", "AAAA")
    world.identities.add("tailscale", "123456789", label="alice@example.com")
    world.identities.block("tailscale", "nAbCdEf123CNTRL")
    world.plan = _plan("public", "https://agents.example.com")
    assert world.run("list") == 0
    day = world.identities.list()["blocked"][0]["at"][:10]
    assert world.output.splitlines() == [
        "Exposure: public (https://agents.example.com via 127.0.0.1:8790)",
        "Passkeys:",
        "  3f2a9c1d  Phone ]0;    for agents.example.com  added 2030-01-01  last used never",
        "Password: on, authenticator code on, 10 recovery codes left",
        "Identities:",
        "  tailscale  123456789  alice@example.com",
        "Confirmed machines: none",
        "Blocked devices:",
        f"  tailscale  nAbCdEf123CNTRL (blocked {day})",
        "Pairing: always available (actl web pair)",
    ]
    found = world.json("list")
    assert set(found) == {
        "exposure",
        "passkeys",
        "password",
        "identities",
        "machines",
        "blocked",
    }
    assert found["exposure"]["class"] == "public"
    secrets = json.loads((world.paths.auth_dir / "password.json").read_text())
    assert secrets["totp"]["secret"] not in world.output and "scrypt" not in world.output


def test_list_of_a_fresh_install_and_of_a_broken_config(world, monkeypatch) -> None:
    assert world.run("list") == 0
    assert "Passkeys: none" in world.output and "Password: not set" in world.output

    def broken(config):
        raise exposure.ExposureError([exposure.Problem("bad_entry", "bad listener", "fix it")])

    monkeypatch.setattr(logincmd.runtime, "plan_for", broken, raising=False)
    assert world.run("list") == 0
    assert "Exposure: unknown (bad listener)" in world.output


def test_try_offers_a_method_for_ten_minutes(world) -> None:
    found = world.json("try", "sample-sso")
    assert found["provider"] == "sample-sso"
    assert world.identities.offered("sample-sso")
    assert world.identities.list()["items"] == []
    assert world.audit("login.try")[-1]["args"] == {"provider": "sample-sso"}
    world.clock.advance(600)
    assert not world.identities.offered("sample-sso")
    world.run("try", "sample-sso")
    assert "Nobody is let in by it" in world.output
    world.identities.add("sample-sso", "alice")
    with pytest.raises(Refused, match="listed"):
        world.run("try", "sample-sso")


def test_try_is_for_methods_that_can_work(world) -> None:
    with pytest.raises(NotFound):
        world.run("try", "nobody")
    with pytest.raises(Refused):
        world.run("try", "password")
    world.sso.configured = False
    with pytest.raises(Refused):
        world.run("try", "sample-sso")
    assert not world.identities.offered("sample-sso")


def test_a_broken_method_does_not_replace_the_last_one_that_works(world) -> None:
    world.plan = _plan("public", "https://box1.example.com")
    world.password_on(second=True)
    world.identities.add("sample-sso", "alice")
    world.sso.configured = lambda: False
    with pytest.raises(Refused) as refused:
        world.run("remove", "password")
    assert refused.value.code == "last_method"
    world.run("remove", "identity", "sample-sso", "alice")  # the broken one may go
    world.identities.add("sample-sso", "alice")
    world.sso.configured = lambda: True
    world.run("remove", "password")
