"""Each action of `act`, and `start`."""

from __future__ import annotations

from typing import Any

import pytest

from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.web.fixture import FixtureBackend
from agentctl_core.web.fixture.data import KEYS

PERSON = Actor("web", human=True, via="click", device="d-test")
AGENT = Actor("mcp", agent="box1/claude-fx13")


@pytest.fixture
def b() -> FixtureBackend:
    return FixtureBackend()


def card(b: FixtureBackend, purpose: str) -> Any:
    return b.agent(KEYS[purpose]).card


def refusal(code: str, call: Any) -> Refused:
    with pytest.raises(Refused) as caught:
        call()
    assert caught.value.code == code
    return caught.value


def act(b: FixtureBackend, purpose: str, action: str, args: dict, actor: Actor = PERSON) -> Any:
    return b.act(KEYS[purpose], action, args, actor)


def test_send_adds_the_turn_then_streams_the_reply(b: FixtureBackend) -> None:
    result = act(b, "marked", "send", {"text": "hello"})
    assert result["sent"] and result["card"].word == "working"
    ref = result["card"].ref
    assert b.transcript(ref).turns[-1].text == "hello"
    b.step(1.9)
    assert b.transcript(ref).turns[-1].role == "user"
    b.step(0.2)
    assert b.transcript(ref).turns[-1].text == "repl"
    b.step(1.0)
    turn = b.transcript(ref).turns[-1]
    assert turn.text == "reply: hello" and card(b, "marked").word == "done"
    assert b.calls[0][0] == "act"


def test_a_second_send_drops_the_first_reply(b: FixtureBackend) -> None:
    act(b, "marked", "send", {"text": "first"})
    b.step(2.1)
    act(b, "marked", "send", {"text": "second"})
    b.step(10)
    texts = [t.text for t in b.transcript(KEYS["marked"]).turns[-3:]]
    assert texts[-1] == "reply: second" and "reply: first" not in texts


def test_send_keeps_attachments_and_checks_them(b: FixtureBackend) -> None:
    one = [{"rel": ".uploads/a.txt", "mime": "text/plain", "bytes": 1}]
    act(b, "marked", "send", {"text": "see", "attachments": one})
    assert b.transcript(KEYS["marked"]).turns[-1].meta["attachments"] == one
    refusal("bad_request", lambda: act(b, "marked", "send", {"text": "x", "attachments": [1]}))


def test_send_refusals(b: FixtureBackend) -> None:
    refusal("permission_pending", lambda: act(b, "permission", "send", {"text": "x"}))
    refusal("dead", lambda: act(b, "dead", "send", {"text": "x"}))
    refusal("subagent", lambda: act(b, "subagent", "send", {"text": "x"}))
    refusal("host_down", lambda: act(b, "stale", "send", {"text": "x"}))
    refusal("bad_request", lambda: act(b, "marked", "send", {"text": " "}))
    refusal("bad_request", lambda: act(b, "marked", "send", {}))
    viewer = Actor("web", role="viewer")
    refusal("viewer", lambda: act(b, "marked", "send", {"text": "x"}, viewer))


def test_answer_a_permission(b: FixtureBackend) -> None:
    since = card(b, "permission").state_since
    args = {"expect_since": since, "choice": "2"}
    refusal("inside_agent", lambda: act(b, "permission", "answer", args, AGENT))
    refusal("bad_request", lambda: act(b, "permission", "answer", {"choice": "1"}))
    refusal("bad_request", lambda: act(b, "permission", "answer", {**args, "choice": "9"}))
    assert act(b, "permission", "answer", args)["answered"]
    assert card(b, "permission").word == "working"
    b.step(5)
    assert card(b, "permission").word == "done"


def test_answer_a_question_of_several_parts(b: FixtureBackend) -> None:
    since = card(b, "form").state_since
    base = {"expect_since": since}
    refusal("bad_request", lambda: act(b, "form", "answer", base | {"parts": []}))
    two = [{"key": "q0", "values": ["stable", "beta"]}, {"key": "q1", "text": "n"}]
    refusal("bad_request", lambda: act(b, "form", "answer", base | {"parts": two}))
    refusal("bad_request", lambda: act(b, "form", "answer", base | {"parts": [{"key": "zz"}]}))
    good = [{"key": "q0", "values": ["beta"]}, {"key": "q1", "text": "one"}]
    assert act(b, "form", "answer", base | {"parts": good})["answered"]
    assert b.transcript(KEYS["form"]).turns[-1].text == "beta; one"


def test_answer_when_nothing_waits_is_stale(b: FixtureBackend) -> None:
    since = card(b, "marked").state_since
    args = {"expect_since": since, "choice": "1"}
    error = refusal("stale", lambda: act(b, "marked", "answer", args))
    assert error.extra["state_since"] == since


def test_kill_needs_confirmation_unless_resting(b: FixtureBackend) -> None:
    busy = card(b, "parent")
    args = {"expect_since": busy.state_since}
    refusal("confirm_required", lambda: act(b, "parent", "kill", args))
    refusal("confirm_required", lambda: act(b, "parent", "kill", args | {"confirm_sid": "no"}))
    refusal("human_only", lambda: act(b, "parent", "kill", args, Actor("web")))
    assert act(b, "parent", "kill", args | {"confirm_sid": busy.sid})["killed"]
    assert card(b, "subagent").word == "dead"
    resting = card(b, "unseen")
    assert act(b, "unseen", "kill", {"expect_since": resting.state_since})["killed"]
    refusal("dead", lambda: act(b, "dead", "kill", {}))


def test_the_starting_agent_may_kill(b: FixtureBackend) -> None:
    sub = card(b, "parent")
    own = b.start(StartSpec("fake", "~", Actor("mcp", agent=sub.ref), prompt="x"))
    args = {"confirm_sid": own.sid}
    assert b.act(own.ref, "kill", args, Actor("mcp", agent=sub.ref))["killed"]


def test_mark_seen_pin_label_name(b: FixtureBackend) -> None:
    assert act(b, "unseen", "mark", {"state": "working"})["card"].word == "working"
    assert act(b, "unseen", "mark", {"state": None})["card"].unseen
    refusal("bad_request", lambda: act(b, "unseen", "mark", {"state": "dead"}))
    stale = act(b, "unseen", "seen", {"expect_since": "1999"})
    assert stale["seen"] is False and stale["why"]
    seen = act(b, "unseen", "seen", {})
    assert seen["seen"] and not seen["card"].unseen and seen["card"].word == "idle"
    assert act(b, "unseen", "pin", {"pinned": True})["card"].pinned
    refusal("bad_request", lambda: act(b, "unseen", "pin", {"pinned": "yes"}))
    assert act(b, "unseen", "label", {"label": "new"})["card"].title == "new"
    assert act(b, "unseen", "name", {"name": "bob"})["card"].name == "bob"
    refusal("bad_request", lambda: act(b, "unseen", "name", {"name": "x" * 41}))


def test_continue_only_a_limited_agent(b: FixtureBackend) -> None:
    refusal("bad_request", lambda: act(b, "marked", "continue", {}))
    result = act(b, "limit", "continue", {})
    assert result["card"].word == "working" and result["card"].limit is None


def test_unknown_action_and_agent(b: FixtureBackend) -> None:
    refusal("bad_request", lambda: act(b, "marked", "fly", {}))
    with pytest.raises(NotFound):
        b.act("box1/nobody", "pin", {}, PERSON)
    sid = card(b, "marked").sid
    assert b.agent(sid).card.key == KEYS["marked"]


def test_start(b: FixtureBackend) -> None:
    spec = StartSpec("claude", "~/src/demo-project", PERSON, prompt="do it", name="n")
    new = b.start(spec)
    assert new.word == "working" and new.name == "n" and new.ref in [c.ref for c in b.fleet().cards]
    b.step(5)
    assert b.agent(new.ref).card.word == "done"
    assert b.transcript(new.ref).turns[-1].text == "reply: do it"
    idle = b.start(StartSpec("fake", "/home/alice", PERSON))
    b.step(5)
    assert b.agent(idle.ref).card.word == "idle" and idle.ref != new.ref


def test_a_start_says_who_asked_and_checks_an_agents_labels(b: FixtureBackend) -> None:
    spec = StartSpec("fake", "~", PERSON)
    assert b.start(spec).started_by == "person" and b.start(spec).spawned_by is None
    labelled = StartSpec("fake", "~", AGENT, origin="planner")
    with pytest.raises(Refused):
        b.start(labelled)
    assert b.start(StartSpec("fake", "~", AGENT)).started_by == "agent"


def test_start_refusals(b: FixtureBackend) -> None:
    with pytest.raises(NotFound):
        b.start(StartSpec("nope", "~", PERSON))
    with pytest.raises(NotFound):
        b.start(StartSpec("fake", "~", PERSON, host="box9"))
    refusal("host_down", lambda: b.start(StartSpec("fake", "~", PERSON, host="box3")))
    refusal("bad_request", lambda: b.start(StartSpec("fake", "rel", PERSON)))
    refusal("bad_request", lambda: b.start(StartSpec("fake", "~", PERSON, prompt="é" * 60_000)))
    refusal("viewer", lambda: b.start(StartSpec("fake", "~", Actor("web", role="viewer"))))


@pytest.mark.parametrize("purpose", ["question", "multiselect"])
def test_answer_single_and_multiple_choice(b: FixtureBackend, purpose: str) -> None:
    waiting = card(b, purpose)
    part = waiting.question.parts[0]
    labels = [o.label for o in part.options][: 2 if part.multi else 1]
    args = {"expect_since": waiting.state_since, "parts": [{"key": part.key, "values": labels}]}
    assert act(b, purpose, "answer", args)["card"].state == "working"


def test_the_screen_has_colour_codes(b: FixtureBackend) -> None:
    assert "\x1b[32m" in b.screen(KEYS["stream"]).text
