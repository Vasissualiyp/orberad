"""What ends with a revoked device, methods that cannot work, and the button of `try`."""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.auth.test_login import CTX, Methods, Provider, World, login

from agentctl_core.auth.exposure import Enrolled
from agentctl_core.auth.login import counted_as
from agentctl_core.auth.types import Availability, Identity
from agentctl_core.kernel.errors import Denied


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def methods() -> Methods:
    return Methods()


# --- everything of a revoked machine ends -----------------------------------------------------


@pytest.mark.parametrize("registered", [True, False])
def test_revoking_an_ambient_device_ends_every_session_of_its_machine(world, registered) -> None:
    providers = [Provider("net", "ambient"), Provider("other", "ambient")]
    service = world.make(*(providers if registered else ()))  # the command line knows none
    world.identities.add("net", "u1")
    world.identities.add("other", "u1")
    first, second, third = (login(service, "net", "u1", "node1") for _ in range(3))
    elsewhere = login(service, "net", "u1", "node2")
    namesake = login(service, "other", "u1", "node1")
    assert service.ended_with(second.id)[0] == second.id
    assert set(service.ended_with(second.id)) == {first.id, second.id, third.id}
    gone = service.revoke(second.id)
    assert gone[0].id == second.id and {d.id for d in gone} == {first.id, second.id, third.id}
    assert {d.revoked_reason for d in gone} == {"manual"}
    assert {d.id for d in world.sessions.devices()} == {elsewhere.id, namesake.id}
    assert [d.id for d in service.revoke(second.id)] == [second.id]
    assert service.ended_with(second.id) == []


def test_the_callers_session_outlives_the_others_of_its_machine(world) -> None:
    service = world.make(Provider("net", "ambient"))
    world.identities.add("net", "u1")
    me, second, third = (login(service, "net", "u1", "node1") for _ in range(3))
    gone = {d.id for d in service.revoke(second.id, keep=me.id)}
    assert gone == {second.id, third.id}
    assert [d.id for d in world.sessions.devices()] == [me.id]
    fourth = login(service, "net", "u1", "node1")
    assert {d.id for d in service.revoke(me.id, keep=me.id)} == {me.id, fourth.id}


@pytest.mark.parametrize("kind", ["redirect", "credential"])
def test_other_methods_end_one_session_only(world, kind) -> None:
    service = world.make(Provider("sso", kind))
    world.identities.add("sso", "u1")
    first, second = (login(service, "sso", "u1", "node1") for _ in range(2))
    assert [d.id for d in service.revoke(first.id)] == [first.id]
    assert [d.id for d in world.sessions.devices()] == [second.id]


def test_ambient_sessions_without_a_hint_are_not_taken_for_one_machine(world) -> None:
    service = world.make(Provider("net", "ambient"))
    issued = [
        world.sessions.issue(Identity("net", "u1"), name="x", role="owner", method="net")[1]
        for _ in range(2)
    ]
    assert [d.id for d in service.revoke(issued[0].id)] == [issued[0].id]


def test_a_revoked_device_leaves_no_pairing_code_behind(world) -> None:
    service = world.service

    def device() -> str:
        return service.pair(world.pairing.create().code, CTX)[1].id

    thief, laptop, host = device(), device(), world.pairing.create().code
    bad, good = (world.pairing.create(by=by).code for by in (thief, laptop))
    service.logout(laptop)  # signing out is no distrust: the phone it is pairing may go on
    service.revoke(thief)
    with pytest.raises(Denied):
        service.pair(bad, CTX)
    assert service.pair(good, CTX) and service.pair(host, CTX)


# --- a method that says it cannot work -------------------------------------------------------


def _raise() -> bool:
    raise OSError("the disk is busy")


@pytest.mark.parametrize(
    ("says", "counted"),
    [
        (False, None),
        (lambda: False, None),
        (True, "sso"),
        (lambda: True, "sso"),
        (lambda: None, "sso"),  # only a plain False: a fault must not shut the owner out
        (0, "sso"),
        (_raise, "sso"),
    ],
)
def test_a_provider_with_broken_settings_counts_for_nothing(world, says, counted) -> None:
    provider = Provider("sso", "redirect")
    provider.configured = says
    service = world.make(provider)
    world.identities.add("sso", "u1")
    assert counted_as(provider) == counted
    assert service.enrolled() == Enrolled(sso=1 if counted else 0)


# --- the button of a method with nobody listed -------------------------------------------------


def test_an_offer_shows_a_button_for_a_while_and_lets_nobody_in(methods) -> None:
    def found(provider: str) -> dict[str, Any]:
        return {m["id"]: m for m in methods.service.methods(CTX)}[provider]

    assert "offered" not in found("sso")
    methods.identities.offer("sso", 600)
    methods.identities.offer("net", 600)
    assert found("sso")["offered"] is True and found("sso")["enrolled"] is False
    assert found("net")["auto"] is False, "nothing is tried by itself"
    for provider in ("sso", "net"):
        with pytest.raises(Denied) as denied:
            methods.service.login(provider, CTX, {"subject": "u1"})
        assert denied.value.code == "not_owner"
    assert methods.service.enrolled() == Enrolled()
    assert methods.lines("login")[-1]["args"]["subject"] == "u1"
    methods.identities.add("sso", "u1")
    assert "offered" not in found("sso")
    methods.clock.advance(600)
    assert "offered" not in found("net")


def test_a_clock_set_back_ends_an_offer(world) -> None:
    world.identities.offer("sso", 600)
    world.clock.advance(-1)
    assert not world.identities.offered("sso")


def test_a_changed_method_leaves_no_code_and_no_proof(methods) -> None:
    methods.identities.add("password", "owner")
    issue = methods.sessions.issue
    owner = Identity("password", "owner")
    mine, thief = (issue(owner, name="x", role="owner", method="password")[1] for _ in "ab")
    methods.stepup.prove(thief.id, "password")
    theirs = methods.pairing.create(by=thief.id).code
    kept = methods.pairing.create(by=mine.id).code
    assert [d.id for d in methods.service.revoke_method("password", keep=mine.id)] == [thief.id]
    assert thief.id not in methods.stepup.proofs
    with pytest.raises(Denied):
        methods.service.pair(theirs, CTX)
    assert methods.service.pair(kept, CTX)


@pytest.mark.parametrize("named", ["net", "far", None])
def test_the_method_that_was_named_is_the_one_confirmed(world, named) -> None:
    near, far = Provider("net", "ambient"), Provider("far", "ambient")
    service = world.make(near, far)
    for provider in (near, far):
        world.identities.add(provider.id, "u1")
        provider.available = lambda ctx: Availability(True)
        provider.verify = lambda ctx, body, name=provider.id: Identity(
            name, "u1", device_hint="node1"
        )
    code = world.pairing.create().code
    device = service.pair(code, CTX, confirm_machine=True, confirm_method=named)[1]
    assert device.method == (named or "net")
    machines = world.identities.list()["machines"]
    assert [m["provider"] for m in machines] == [named or "net"]
