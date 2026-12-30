"""What the owner is told of a linked chat: notes, the page's routes, the command line."""

from __future__ import annotations

import argparse
import io
import json
from types import SimpleNamespace

import pytest

from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.links import LinkStore
from agentctl_core.cli import notify as notify_cli
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.contrib import NotifyChannel
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.types import Event
from agentctl_core.notify.kinds import KINDS
from agentctl_core.notify.store import PushStore
from agentctl_core.testing.web import InProcessServer
from agentctl_core.web import cmd, notes
from agentctl_core.web.contrib import WebCore
from agentctl_core.web.pages import Pages
from agentctl_core.web.routes.contrib import ApiRoutes

from .conftest import CHANNEL, SUBJECT, Plugin


def events(chat, *names: str) -> list[Event]:
    journal = Journal(chat.paths.journal_dir, clock=chat.clock)
    found = [e for day in journal.days() for _, e in journal.read(day)]
    return [e for e in found if e.name in names]


def runner(chat, sent: list, allowed: bool = True) -> notes.Runner:
    return notes.Runner(
        backend=SimpleNamespace(now=chat.clock.now),
        bus=Bus(),
        journal=Journal(chat.paths.journal_dir, clock=chat.clock),
        sessions=chat.sessions,
        store=PushStore(chat.paths),
        channels=[NotifyChannel("page", lambda n, t: sent.append((t["device"], n)), True)],
        kinds=KINDS,
        clock=chat.clock,
        chat=lambda channel: ("Sample chat", allowed),
    )


def told(chat, **how) -> list[tuple[str, str, str]]:
    """(device, title, text) of the notes of everything journaled about chats."""
    sent: list = []
    found = runner(chat, sent, **how)
    for event in events(chat, "device.added", "device.revoked", "device.refused"):
        if event.name != "device.added" or event.data["method"] != "pair":
            found.on_event(event)
    return [(device, note["title"], note["text"]) for device, note in sent]


def test_linking_unlinking_and_wrong_codes_are_told_once_to_owner_devices(chat) -> None:
    first = chat.link()
    second = chat.link()  # replaces the first
    chat.handle.unlink(second.id)
    third = chat.link()
    chat.sessions.revoke(third.id)
    assert chat.handle.redeem("AAAAAAAA", SUBJECT, "x") is None
    said = told(chat)
    assert {device for device, _, _ in said} == {chat.owner.id}  # never a chat
    assert [(title, text) for _, title, text in said] == [
        ("Chat linked", "my chat: can answer prompts"),
        ("Chat unlinked", "my chat (linked again)"),
        ("Chat linked", "my chat: can answer prompts"),
        ("Chat unlinked", "my chat (unlinked from the chat)"),
        ("Chat linked", "my chat: can answer prompts"),
        ("Chat unlinked", "my chat (signed out by you)"),
        ("Wrong code in a chat", "Sample chat"),
    ]
    assert first.id != second.id


def test_the_note_of_a_chat_that_cannot_answer(chat) -> None:
    chat.link(answers=False)
    ((device, _, text),) = told(chat)  # the linked chat itself gets nothing
    assert device == chat.owner.id and text == "my chat: cannot answer prompts"


def test_guessing_in_a_chat_does_not_use_up_the_notes_of_a_device(chat) -> None:
    for _ in range(40):
        chat.handle.redeem("AAAAAAAA", SUBJECT, "x")
    sent: list = []
    found = runner(chat, sent)
    for event in events(chat, "device.refused"):
        found.on_event(event)
    assert len(sent) == 1
    found.request({"kind": "permission", "title": "a prompt"})
    assert len(sent) == 2
    assert len([line for line in chat.audit() if '"channel.refused"' in line]) == 40


def test_a_bus_event_without_a_method_says_nothing(chat) -> None:
    sent: list = []
    device = chat.link()
    runner(chat, sent).on_event(Event("device.revoked", {"id": device.id}))
    assert sent == []


def test_the_audit_names_each_step_and_no_code(chat) -> None:
    code = chat.code()
    device = chat.handle.redeem(code, SUBJECT, "my chat")
    chat.handle.redeem("AAAAAAAA", SUBJECT, "x")
    chat.handle.unlink(device.id)
    lines = chat.audit()
    actions = [json.loads(line)["action"] for line in lines]
    assert actions[-3:] == ["channel.link", "channel.refused", "channel.unlink"]
    assert not [line for line in lines if code in line or SUBJECT in line]


def test_the_command_line_names_a_chat(chat) -> None:
    chat.link()
    out = io.StringIO()
    args = argparse.Namespace(web_command="devices", json=False, booted=chat.booted)
    assert cmd.command.run(args, out) == 0
    assert "my chat  Sample chat (chat, can answer prompts)" in out.getvalue()
    listed = io.StringIO()
    args = argparse.Namespace(action="devices", json=True, booted=chat.booted, device=None)
    notify_cli.Command().run(args, listed)
    assert "my chat" not in listed.getvalue() and "laptop" in listed.getvalue()


@pytest.fixture
def server():
    contributors = [Auth(), WebCore(), ApiRoutes(), Pages(), Plugin()]
    settings = {"agents": {"answer_from": [CHANNEL]}}
    with InProcessServer(contributors, settings=settings) as found:
        yield found


def test_the_code_route_needs_a_fresh_proof_of_an_owner(server) -> None:
    path, body = f"/api/channels/{CHANNEL}/code", {"via": "click"}
    assert server.session(fresh=False).post(path, body).status == 403
    assert server.session(role="viewer").post(path, body).status == 403
    assert server.session(role="viewer").get("/api/channels").status == 403
    owner = server.session()
    assert owner.post("/api/channels/sample-chat.nobody/code", body).status == 404
    made = owner.post(path, body).json()
    assert made["answers"] is True and len(made["code"].replace("-", "")) == 8
    statuses = [owner.post(path, body).status for _ in range(3)]
    assert statuses == [200, 200, 409]


def test_the_page_lists_a_chat_and_signs_it_out(server) -> None:
    owner = server.session()
    made = owner.post(f"/api/channels/{CHANNEL}/code", {"via": "click"}).json()
    sessions = LinkStore(Paths.from_env())
    paired = [d for d in sessions.devices() if d.method == "pair"]
    device = sessions.link(CHANNEL, SUBJECT, name="my chat", answers=True, by=paired[0].id)
    assert made["code"]
    (channel,) = owner.get("/api/channels").json()["channels"]
    assert (channel["id"], channel["title"], channel["answers_allowed"]) == (
        CHANNEL,
        "Sample chat",
        True,
    )
    assert [link["id"] for link in channel["links"]] == [device.id]
    rows = {row["id"]: row for row in owner.get("/api/devices").json()["devices"]}
    assert rows[device.id]["channel"] == {"id": CHANNEL, "title": "Sample chat", "answers": True}
    assert "channel" not in rows[paired[0].id]
    server.context.answer_from = ()  # what the config says at the next start
    rows = {row["id"]: row for row in owner.get("/api/devices").json()["devices"]}
    assert rows[device.id]["channel"]["answers"] is False
    assert owner.post(f"/api/devices/{device.id}/revoke", {}).status == 200
    assert owner.get("/api/channels").json()["channels"][0]["links"] == []
