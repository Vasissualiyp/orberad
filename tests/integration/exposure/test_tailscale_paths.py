"""Signing in by Tailscale, from the request on a listener to the device session.

The `tailscale` command is a stand-in; the pipeline stages, the provider, the owner list and
the sessions are the real ones.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentctl_core.auth.audit import Audit
from agentctl_core.auth.exposure import TAILNET_V4
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.login import LoginService
from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.tailscale import Tailscale, TailscaleProvider
from agentctl_core.auth.types import Identity
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import Denied
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.web import exchange, fake_context
from agentctl_core.web.pipeline import client, host, listener, run, trust

FAKE = Path(__file__).with_name("fake_tailscale.py")
PUBLIC = "https://box1.example.com"
PEER = str(TAILNET_V4[7])
SHARED = str(TAILNET_V4[8])
TAGGED = str(TAILNET_V4[9])
UNKNOWN = str(TAILNET_V4[10])
OWN = str(TAILNET_V4[1])
SERVE = run.Listener("ts", "tailscale", "", 0, unix="/tmp/ts.sock", peers=(0,))
DIRECT = run.Listener("direct", "tailscale", OWN, 443, tls=True)


def _node(user: int, login: str, node: str, **extra: object) -> dict:
    return {
        "Node": {"StableID": node, "ComputedName": "phone", **extra},
        "UserProfile": {"ID": user, "LoginName": login},
    }


WHOIS = {
    PEER: _node(1001, "alice@example.com", "nPHONE"),
    f"{PEER}:40000": _node(1001, "alice@example.com", "nPHONE"),
    SHARED: _node(2002, "bob@example.com", "nSHARED", Sharer=2002),
    TAGGED: _node(1001, "alice@example.com", "nTAG", Tags=["tag:server"]),
    OWN: _node(1001, "alice@example.com", "nOWN"),
}
STATUS = {"Self": {"ID": "nOWN", "UserID": 1001, "TailscaleIPs": [OWN]}}


class World:
    def __init__(self, binary: Path) -> None:
        self.context = fake_context(public_url=PUBLIC)
        paths = Paths.from_env()
        clock = self.context.clock
        config = Config({"web": {"tailscale": {"bin": str(binary), "timeout_s": 10}}})
        self.identities = Identities(paths, clock=clock)
        self.sessions = SessionStore(paths, clock=clock)
        self.provider = TailscaleProvider(lambda: Tailscale(config))
        self.audit = Audit(paths, clock=clock)
        self.login = LoginService(
            self.sessions,
            Pairing(paths, clock=clock),
            self.identities,
            self.audit,
            [self.provider],
        )
        self.identities.add("tailscale", "1001", label="alice", by="cli")
        for subject, hint in (("1001", "nPHONE"), ("2002", "nSHARED")):
            self.identities.remember(Identity("tailscale", subject, device_hint=hint), by="test")

    def request(self, where, headers: dict, *, uid: int | None = 0, peer: str = "unix"):
        """The exchange past the client stage, or the refusal."""
        ex = exchange(
            "POST", headers=headers, listener=where, peer=peer, peer_uid=uid,
            peer_port=40000, context=self.context,
        )  # fmt: skip
        for stage in (listener.stage, host.stage, client.stage):
            if (refused := stage(ex)) is not None:
                return None, refused
        return ex, None

    def serve(self, address: str = PEER, login: str = "alice@example.com", **kwargs):
        headers = {
            "host": "localhost",
            "x-forwarded-host": "box1.example.com",
            "x-forwarded-proto": "https",
            "x-forwarded-for": address,
            "tailscale-user-login": login,
        }
        return self.request(SERVE, headers, **kwargs)

    def sign_in(self, ex):
        ctx = trust.login_context(ex)
        identity = self.provider.verify(ctx, {"purpose": "login"})
        return self.login.complete(identity, ctx, provider="tailscale", name=identity.label)

    def denied(self, ex) -> str:
        with pytest.raises(Denied) as refused:
            self.sign_in(ex)
        assert self.sessions.devices() == []
        return refused.value.code


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"whois": WHOIS, "status": STATUS}))
    monkeypatch.setenv("FAKE_TAILSCALE_ANSWERS", str(answers))
    return World(FAKE)


def test_a_listed_user_behind_serve_gets_a_device_with_its_node(world: World) -> None:
    ex, _ = world.serve()
    _token, device = world.sign_in(ex)
    assert (device.method, device.subject, device.device_hint) == ("tailscale", "1001", "nPHONE")
    assert device.name == "alice@example.com on phone"
    assert device.last_address == PEER


def test_a_listed_user_directly_gets_a_device_without_any_header(world: World) -> None:
    headers = {"host": f"{OWN}:443", "tailscale-user-login": "mallory@example.com"}
    ex, _ = world.request(DIRECT, headers, uid=None, peer=PEER)
    assert world.sign_in(ex)[1].subject == "1001"


@pytest.mark.parametrize(
    ("address", "login", "code"),
    [
        (TAGGED, "alice@example.com", "tagged"),
        (UNKNOWN, "alice@example.com", "whois"),
        (PEER, "bob@example.com", "mismatch"),
        (SHARED, "bob@example.com", "not_owner"),
    ],
)
def test_who_is_refused(world: World, address: str, login: str, code: str) -> None:
    ex, _ = world.serve(address, login)
    assert world.denied(ex) == code


def test_a_shared_in_user_that_the_owner_listed_signs_in(world: World) -> None:
    world.identities.add("tailscale", "2002", label="bob", by="cli")
    ex, _ = world.serve(SHARED, "bob@example.com")
    assert world.sign_in(ex)[1].subject == "2002"


def test_a_blocked_node_is_refused(world: World) -> None:
    world.identities.block("tailscale", "nPHONE")
    ex, _ = world.serve()
    assert world.denied(ex) == "not_owner"


def test_a_process_of_the_owner_cannot_even_try(world: World) -> None:
    ex, _ = world.serve(uid=os.getuid())
    assert not world.provider.available(trust.login_context(ex)).ok
    assert world.denied(ex) == "unavailable"


def test_this_machine_itself_is_not_signed_in_directly(world: World) -> None:
    ex, _ = world.request(DIRECT, {"host": f"{OWN}:443"}, uid=None, peer=OWN)
    assert world.denied(ex) == "unavailable"


def test_funnel_is_refused_before_anything_is_asked(world: World) -> None:
    headers = {"host": "localhost", "tailscale-funnel-request": "?1"}
    ex, refused = world.request(SERVE, headers)
    assert ex is None and refused.status == 403 and b'"funnel"' in refused.body


def test_this_machine_itself_is_not_signed_in_behind_serve(world: World) -> None:
    """An agent, or another user of this machine, can open its own tailnet name."""
    ex, _ = world.serve(OWN)
    assert world.denied(ex) == "this_machine"
