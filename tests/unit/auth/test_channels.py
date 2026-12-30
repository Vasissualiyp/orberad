"""Linking a chat: who gets the handle, which codes serve, and how a link ends."""

from __future__ import annotations

import threading
import types

import pytest

from agentctl_core.agents import rails
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.channels import Channel, pairing_for
from agentctl_core.auth.login import LoginService
from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.types import LoginContext
from agentctl_core.kernel.errors import Denied, NotFound, Refused
from agentctl_core.model.types import Actor

from .conftest import CHANNEL, SUBJECT


def refused(code, call, *args, **kwargs):
    with pytest.raises(Refused) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code, caught.value
    return caught.value


def audit_of(chat) -> Audit:
    return Audit(chat.paths, clock=chat.clock)


def no_identities():
    return types.SimpleNamespace(list=lambda: {"items": []})


def test_the_handle_has_exactly_these_public_methods() -> None:
    public = {name for name in dir(Channel) if not name.startswith("_")}
    assert public == {
        "code", "waiting", "redeem", "links", "seen", "linked", "unlink",
        "may_answer", "prompt", "answer",
    }  # fmt: skip


def test_no_plugin_gets_the_handle_of_another(chat) -> None:
    assert chat.booted.services.get("core.persons") is None
    with pytest.raises(ValueError, match="not a channel of other-chat"):
        chat.other.api.person_channel(CHANNEL)
    with pytest.raises(NotFound):
        chat.plugin.api.person_channel("sample-chat.nobody")


def test_a_handle_that_another_plugins_code_uses_does_nothing(chat) -> None:
    device = chat.link()
    code = "def use(call, *args): return call(*args)"
    module = types.ModuleType("actl_other_chat.use")
    exec(code, module.__dict__)
    for call, args in (
        (chat.handle.links, ()),
        (chat.handle.may_answer, (device.id,)),
        (chat.handle.unlink, (device.id,)),
    ):
        refused("human_only", module.use, call, *args)
    assert chat.handle.links() == (device,)


def test_a_code_of_the_page_links_a_chat_that_can_answer(chat) -> None:
    assert not chat.handle.waiting()
    code = chat.code(name="Sample")
    assert chat.handle.waiting()
    device = chat.handle.redeem(code.lower(), SUBJECT, "my chat")
    assert (device.method, device.role, device.name) == (f"channel:{CHANNEL}", "owner", "Sample")
    assert device.x == {"answers": True, "by": chat.owner.id}
    assert chat.handle.may_answer(device.id) == ""
    assert (
        chat.sessions.lookup("anything") is None
        and "hash" not in (chat.paths.auth_dir / "devices.json").read_text().split(device.id, 1)[1]
    )


def test_a_code_of_the_command_line_never_answers(chat) -> None:
    device = chat.link(answers=False)
    assert device.x["answers"] is False
    assert "command line" in chat.handle.may_answer(device.id)
    refused("human_only", chat.answer, device, chat.agent())
    assert chat.harness.answers == []


def test_the_server_makes_no_code_of_its_own(world) -> None:
    refused("human_only", world.boot(surface="web").handle.code)


def test_an_agent_cannot_make_a_code(monkeypatch, world) -> None:
    monkeypatch.setattr(rails, "cli_actor", lambda: Actor("cli", agent="box1/abc"))
    refused("inside_agent", world.boot().handle.code)


def test_wrong_codes_are_all_alike_and_lock_their_channel_only(chat) -> None:
    used = chat.code()
    assert chat.handle.redeem(used, "someone-else", "x")
    expired = chat.code()
    chat.clock.advance(301)
    browser = Pairing(chat.paths, clock=chat.clock).create().code
    other = chat.code(channel="other-chat.owner")
    live = chat.code()
    for wrong in (used, expired, "not a code", browser, other):
        assert chat.handle.redeem(wrong, SUBJECT, "x") is None
    assert chat.handle.links()[0].subject == "someone-else"
    for _ in range(5):
        assert chat.handle.redeem("AAAAAAAA", SUBJECT, "x") is None
    assert chat.handle.redeem(live, SUBJECT, "x") is None  # ten failures: locked
    status = Pairing(chat.paths, clock=chat.clock).status()
    assert not status["locked"] and status["fails"] == 0
    assert len(chat.journal_of("device.refused")) == 11


def test_a_chat_code_pairs_no_browser(chat) -> None:
    code = chat.code()
    pairing = Pairing(chat.paths, clock=chat.clock)
    login = LoginService(chat.sessions, pairing, no_identities(), audit_of(chat))
    ctx = LoginContext("http://localhost", True, "localhost", "t", "none", "127.0.0.1")
    with pytest.raises(Denied):
        login.pair(code, ctx)


def test_the_code_of_a_device_signed_out_meanwhile_is_refused(chat) -> None:
    code = chat.code()
    chat.sessions.revoke(chat.owner.id)
    assert chat.handle.redeem(code, SUBJECT, "x") is None
    assert chat.handle.links() == ()


def test_one_code_redeemed_twice_at_once_links_once(chat) -> None:
    code, found = chat.code(), []
    threads = [
        threading.Thread(target=lambda n=n: found.append(chat.handle.redeem(code, f"c{n}", "x")))
        for n in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(device is None for device in found) == [False, True]


def test_at_most_three_codes_wait(chat) -> None:
    pairing = pairing_for(chat.paths, CHANNEL, chat.clock)
    for _ in range(3):
        chat.handle.code()
    refused("busy", chat.handle.code)
    assert pairing.status()["outstanding"] == 3


def test_linking_again_replaces_and_each_end_is_journaled_once(chat) -> None:
    first = chat.link()
    second = chat.link()
    assert chat.handle.links() == (second,) and first.id != second.id
    chat.handle.unlink(second.id)
    with pytest.raises(NotFound):
        chat.handle.unlink(second.id)
    ends = chat.journal_of("device.revoked")
    assert len(ends) == 2 and '"replaced"' in ends[0] and '"unlinked"' in ends[1]
    assert all('"channel:sample-chat.owner"' in line for line in ends)


def test_a_wrong_or_ended_link_is_nobody(chat) -> None:
    device = chat.link()
    assert chat.handle.seen(device.id, SUBJECT) and chat.handle.linked(device.id, SUBJECT)
    for one, subject in ((device.id, "x"), ("00000000", SUBJECT), (chat.owner.id, SUBJECT)):
        assert chat.handle.seen(one, subject) is None
        assert not chat.handle.linked(one, subject)
    chat.sessions.revoke(device.id)
    assert chat.handle.seen(device.id, SUBJECT) is None
    assert not chat.handle.linked(device.id, SUBJECT)


def test_an_idle_link_ends_and_asking_does_not_prolong_it(chat) -> None:
    device = chat.link()
    chat.clock.advance(6 * 86400)
    assert chat.handle.linked(device.id, SUBJECT)
    assert chat.handle.links()[0].last_seen == device.last_seen
    chat.clock.advance(2 * 86400)
    assert not chat.handle.linked(device.id, SUBJECT)
    assert chat.handle.seen(device.id, SUBJECT) is None
    assert chat.handle.links() == ()  # expired on the spot


def test_using_a_link_keeps_it_until_its_life_ends(chat) -> None:
    device = chat.link()
    for _ in range(14):
        chat.clock.advance(6 * 86400)
        assert chat.handle.seen(device.id, SUBJECT)
    chat.clock.advance(7 * 86400)
    assert chat.handle.seen(device.id, SUBJECT) is None


def test_a_linked_chat_is_no_way_to_sign_in(chat) -> None:
    login = LoginService(chat.sessions, Pairing(chat.paths), no_identities(), audit_of(chat))
    before = login.enrolled().owner_devices
    device = chat.link()
    assert login.enrolled().owner_devices == before
    assert login.revoke(device.id) == [chat.sessions.revoked()[0]]
    assert chat.sessions.valid(chat.owner.id)


def test_a_provider_cannot_call_itself_a_channel(chat) -> None:
    provider = types.SimpleNamespace(id=f"channel:{CHANNEL}")
    with pytest.raises(ValueError, match="taken"):
        LoginService(chat.sessions, None, None, None, [provider])
