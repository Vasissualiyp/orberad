"""Answering from a chat: what binds a tap, who may not, and what the tap may not do."""

from __future__ import annotations

import copy
import dataclasses
import importlib
import pickle
import threading

import pytest

from agentctl_core import agents
from agentctl_core.agents import rails, taps
from agentctl_core.agents.shown import digest
from agentctl_core.auth.channels import PromptChanged
from agentctl_core.hosts import route
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor, Answer, Option, Question, QuestionPart

from .conftest import CHANNEL, SUBJECT, permission

YES = Answer(choice="1", label="Yes")


def refused(code, call, *args, **kwargs):
    with pytest.raises(Refused) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code, caught.value
    return caught.value


def test_a_linked_chat_answers(chat) -> None:
    device, rec = chat.link(), chat.agent()
    assert chat.handle.prompt(f"box1/{rec.key}").digest == digest(rec)
    out = chat.answer(device, rec)
    assert out.state == "working" and chat.harness.answers == [(rec.key, YES)]
    (line,) = chat.journal_of("agent.answered")
    assert '"surface":"plugin:sample-chat"' in line.replace(" ", "")
    assert device.id in line
    said = [one for one in chat.audit() if '"agent.answer"' in one]
    assert len(said) == 1 and SUBJECT not in said[0] and "Bash" not in said[0]


def test_a_question_is_answered(chat) -> None:
    part = QuestionPart("q0", "Colour?", options=(Option(1, "Red"),), custom=False)
    device = chat.link()
    rec = chat.agent()
    rec = chat.ctx.store.set_state(
        rec.key, "waiting_input", source="hook", event="t",
        fields={"question": Question("claude", (part,))},
    )  # fmt: skip
    given = [{"key": "q0", "values": ["Red"]}]
    chat.answer(device, rec, choice=None, label="", parts=given)
    assert chat.harness.answers[0][1].parts == tuple(given)


def test_a_menu_of_the_program_itself_is_not_answered(chat) -> None:
    """Folder trust and settings are asked in such menus, read off the screen."""
    device, rec = chat.link(), chat.agent()
    part = QuestionPart("q0", "Do you trust this folder?", options=(Option(1, "Yes"),))
    rec = chat.ctx.store.set_state(
        rec.key, "waiting_input", source="scrape", event="t",
        fields={"question": Question("screen", (part,))},
    )  # fmt: skip
    given = [{"key": "q0", "values": ["Yes"]}]
    refused("unsupported", chat.answer, device, rec, choice=None, label="", parts=given)
    assert chat.harness.answers == []


def test_only_an_answer_that_was_typed_keeps_a_link(chat) -> None:
    device, rec = chat.link(), chat.agent()
    chat.clock.advance(3600)
    refused("stale", chat.answer, device, rec, shown="0" * 64)
    assert chat.handle.links()[0].last_seen == device.last_seen
    chat.answer(device, rec)
    assert chat.handle.links()[0].last_seen > device.last_seen


def test_without_answer_from_nothing_is_answered(world) -> None:
    chat = world.boot(answer_from=())
    device, rec = chat.link(), chat.agent()
    assert "answer_from" in chat.handle.may_answer(device.id)
    refused("human_only", chat.answer, device, rec)
    assert chat.harness.answers == []


def test_only_the_listed_channel_answers(world) -> None:
    chat = world.boot(answer_from=("other-chat.owner",))
    refused("human_only", chat.answer, chat.link(), chat.agent())


@pytest.mark.parametrize(
    "end", ["guessed", "browser", "subject", "revoked", "idle", "expired", "replaced"]
)
def test_a_wrong_or_ended_link_cannot_answer(chat, end: str) -> None:
    device, more = chat.link(), {}
    if end == "guessed":
        device = dataclasses.replace(device, id="00000000")
    elif end == "browser":
        device = chat.owner
    elif end == "subject":
        more = {"subject": "somebody"}
    elif end == "revoked":
        chat.sessions.revoke(device.id)
    elif end == "idle":
        chat.clock.advance(8 * 86400)
    elif end == "expired":
        for _ in range(16):
            chat.clock.advance(6 * 86400)
            chat.handle.seen(device.id, SUBJECT)
    else:
        chat.link()
    refused("human_only", chat.answer, device, chat.agent(), **more)
    assert chat.harness.answers == []


@pytest.mark.parametrize("change", ["text", "label", "input", "id", "since", "agent"])
def test_the_answer_is_for_what_was_shown(chat, change: str) -> None:
    device, rec = chat.link(), chat.agent()
    old = permission()
    other = {
        "text": permission(text="Bash: rm -rf x"),
        "label": permission(options=(Option(1, "Yes"), Option(2, "No"))),
        "input": permission(input="a: b"),
        "id": permission(id="h2"),
    }
    now = rec
    if change in other:
        now = chat.ctx.store.set_state(
            rec.key, "needs_permission", source="hook", event="t",
            fields={"permission": other[change]},
        )  # fmt: skip
        assert now.state_since == rec.state_since
    elif change == "since":
        chat.clock.advance(1)
        chat.ctx.store.set_state(rec.key, "working", source="hook", event="t")
        now = chat.ctx.store.set_state(
            rec.key, "needs_permission", source="hook", event="t", fields={"permission": old}
        )
    else:
        now = chat.agent()
    given = {"shown": digest(rec), "expect_since": rec.state_since}
    error = refused("stale", chat.answer, device, now, **given)
    assert isinstance(error, PromptChanged) and error.prompt.digest == digest(now)
    assert chat.harness.answers == []


@pytest.mark.parametrize(
    ("asked", "code"),
    [(permission(whole=False), "unsupported"), (permission(options=()), "stale")],
)
def test_a_prompt_not_shown_whole_or_without_choices_is_refused(chat, asked, code) -> None:
    refused(code, chat.answer, chat.link(), chat.agent(asked))
    assert chat.harness.answers == []


def test_two_taps_at_once_type_one_answer(chat, monkeypatch) -> None:
    device, rec = chat.link(), chat.agent()
    entered, go, codes = threading.Event(), threading.Event(), []

    def slow(record, answer) -> None:
        entered.set()
        go.wait(5)
        chat.harness.answers.append((record.key, answer))

    monkeypatch.setattr(chat.harness, "answer", slow)

    def tap() -> None:
        try:
            chat.answer(device, rec)
        except Refused as error:
            codes.append(error.code)

    first = threading.Thread(target=tap)
    first.start()
    assert entered.wait(5)
    tap()
    go.set()
    first.join()
    assert len(chat.harness.answers) == 1 and codes == ["busy"]


def between_check_and_lock(chat, monkeypatch, do) -> None:
    """Run `do` after the first check of an answer, before the one under the lock."""
    module = importlib.import_module("agentctl_core.agents.answer")

    lock = module._lock

    def hooked(rec):
        do()
        return lock(rec)

    monkeypatch.setattr(module, "_lock", hooked)


def test_a_change_between_the_check_and_the_lock_refuses(chat, monkeypatch) -> None:
    device, rec = chat.link(), chat.agent()
    between_check_and_lock(
        chat,
        monkeypatch,
        lambda: chat.ctx.store.set_state(
            rec.key, "needs_permission", source="hook", event="t",
            fields={"permission": permission(text="Bash: rm")},
        ),
    )  # fmt: skip
    refused("stale", chat.answer, device, rec)
    assert chat.harness.answers == []


def test_a_revoke_between_the_check_and_the_lock_refuses(chat, monkeypatch) -> None:
    device, rec = chat.link(), chat.agent()
    between_check_and_lock(chat, monkeypatch, lambda: chat.sessions.revoke(device.id))
    refused("human_only", chat.answer, device, rec)
    assert chat.harness.answers == []


def plugin_actors(device):
    real = Actor("plugin:sample-chat", human=True, device=device.id)
    return [
        real,
        dataclasses.replace(Actor("web", human=True), surface="plugin:sample-chat"),
        pickle.loads(pickle.dumps(real)),
    ]


def test_no_actor_of_a_plugin_is_a_person(chat) -> None:
    device, rec = chat.link(), chat.agent()
    ref = f"box1/{rec.key}"
    backend = chat.booted.services.require("core.backend")
    args = {"choice": "1", "label": "Yes", "expect_since": rec.state_since}
    for actor in plugin_actors(device):
        bound = {"actor": actor, "expect_since": rec.state_since}
        refused("human_only", agents.answer, ref, YES, **bound)
        refused("human_only", route.answer, ref, YES, **bound)
        refused("human_only", backend.act, ref, "answer", args, actor)
    assert chat.harness.answers == []


def test_a_tap_is_for_one_prompt_answer_and_action(chat) -> None:
    device, rec, other = chat.link(), chat.agent(), chat.agent()
    ref, shown = f"box1/{rec.key}", digest(rec)
    actor = Actor("plugin:sample-chat", device=device.id)
    mint = lambda: taps.mint(CHANNEL, ref, shown, YES, lambda: True)  # noqa: E731
    given = {"actor": actor, "expect_since": rec.state_since, "shown": shown}
    tap = mint()
    for make in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError):
            make(tap)
    with pytest.raises(Refused):
        agents.answer(f"box1/{other.key}", YES, tap=mint(), **given | {"shown": digest(other)})
    refused("human_only", agents.answer, ref, Answer("3", "No"), tap=mint(), **given)
    refused("bad_request", agents.answer, ref, YES, tap=mint(), **given | {"shown": None})
    agents.answer(ref, YES, tap=tap, **given)
    refused("human_only", agents.answer, ref, YES, tap=tap, **given)
    assert chat.harness.answers == [(rec.key, YES)]


def test_with_a_live_tap_every_other_action_is_as_without(chat) -> None:
    device, rec = chat.link(), chat.agent()
    ref = f"box1/{rec.key}"
    tap = taps.mint(CHANNEL, ref, digest(rec), YES, lambda: True)
    actor = Actor("plugin:sample-chat", device=device.id)

    def outcome(action: str, **more) -> str:
        try:
            rails.check(actor, action, rec, rec.state_since, **more)
        except Refused as error:
            return error.code
        return "allowed"

    for closed in ("kill", "delete", "send_force"):
        assert closed in rails.ACTIONS
        assert outcome(closed, tap=tap) == outcome(closed) == "human_only"
    for plain in ("model", "start"):  # a plugin may do these, a tap or none
        assert outcome(plain, tap=tap) == outcome(plain) == "allowed"
    for unknown in ("trust", "settings"):  # no action on an agent at all
        assert outcome(unknown, tap=tap) == outcome(unknown) == "bad_request"
    for action in rails.ACTIONS - {"answer"}:
        assert outcome(action, tap=tap) == outcome(action), action
    assert outcome("answer") == "human_only" and outcome("answer", tap=tap) == "allowed"
    other = chat.agent()
    with pytest.raises(Refused, match="only a person"):
        rails.check(actor, "answer", other, other.state_since, tap=tap)  # made for `rec`
    inside = dataclasses.replace(actor, agent="box1/abc")
    with pytest.raises(Refused, match="an agent cannot"):
        rails.check(inside, "answer", rec, rec.state_since, tap=tap)
    taps.done(tap)
    assert outcome("answer", tap=tap) == "human_only"


def test_a_tap_inside_an_agent_is_refused(chat, monkeypatch) -> None:
    device, rec = chat.link(), chat.agent()
    monkeypatch.setattr(rails, "inside_agent", lambda *a, **k: "box1/abc")
    refused("inside_agent", chat.answer, device, rec)
    assert chat.harness.answers == []


def test_no_mcp_tool_answers(chat) -> None:
    names = [tool.name for tool in chat.booted.points.items("core.mcp_tools")]
    assert not [name for name in names if "answer" in name]
