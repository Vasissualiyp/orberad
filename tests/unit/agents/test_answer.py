import json

import pytest

from agentctl_core import agents
from agentctl_core.agents.answer import _lock
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import (
    Actor,
    Answer,
    Option,
    Permission,
    Question,
    QuestionPart,
)

PERSON = Actor("cli", human=True, device="d1")
YES = Answer(choice="1", label="Yes")
PERMISSION = Permission("Bash: touch demo", options=(Option(1, "Yes"), Option(2, "No")))
COLOURS = (Option(1, "Red", "r"), Option(2, "Blue"))
QUESTION = Question(
    kind="claude",
    parts=(
        QuestionPart("q0", "Colour?", options=COLOURS, custom=False),
        QuestionPart("q1", "Fruits?", options=(Option(1, "Apple"),), multi=True),
        QuestionPart("q2", "Note?", kind="text", required=False),
    ),
)


def asking(env, state="needs_permission", **fields):
    rec = env.start()
    if state == "needs_permission":
        fields.setdefault("permission", PERMISSION)
    env.clock.advance(1)
    return env.ctx.store.set_state(rec.key, state, source="hook", event="t", fields=fields)


def refused(code, rec, ans=YES, actor=PERSON, since=None):
    with pytest.raises(Refused) as caught:
        agents.answer(rec.key, ans, actor=actor, expect_since=since or rec.state_since)
    assert caught.value.code == code, caught.value


def test_a_permission_is_answered_once(env) -> None:
    rec = asking(env)
    env.clock.advance(1)
    out = agents.answer(rec.key, YES, actor=PERSON, expect_since=rec.state_since)
    assert out.state == "working" and env.harness.answers == [(rec.key, YES)]
    (event,) = [e for e in map(json.loads, env.journal()) if e["name"] == "agent.answered"]
    assert event["data"] == {
        "key": rec.key,
        "what": "permission",
        "surface": "cli",
        "choice": "1",
        "labels": ["Yes"],
        "device": "d1",
    }


@pytest.mark.parametrize(
    ("actor", "code"),
    [
        (Actor("cli"), "human_only"),
        (Actor("mcp", agent="box1/claude-parent"), "inside_agent"),
        (Actor("web", human=True, role="viewer"), "viewer"),
    ],
)
def test_only_the_owner_answers(env, actor, code) -> None:
    refused(code, asking(env), actor=actor)
    assert env.harness.answers == []


def test_stale_dead_and_subagent(env) -> None:
    rec = asking(env)
    refused("stale", rec, since="2000-01-01T00:00:00+00:00")
    with pytest.raises(Refused):
        agents.answer(rec.key, YES, actor=PERSON, expect_since="")
    env.ctx.store.set_fields(rec.key, {"parent": "memory-x"}, source="test")
    refused("subagent", rec)
    dead = env.ctx.store.set_state(asking(env).key, "dead", source="t", event="t")
    refused("dead", dead)
    refused("stale", env.start())


@pytest.mark.parametrize(
    ("ans", "code"),
    [
        (Answer(choice="1"), "bad_request"),
        (Answer(label="Yes"), "bad_request"),
        (Answer(choice="2", label="Yes"), "stale"),
        (Answer(choice="3", label="Maybe"), "stale"),
    ],
)
def test_a_permission_needs_an_offered_pair(env, ans, code) -> None:
    refused(code, asking(env), ans)


def parts(*items) -> Answer:
    return Answer(parts=tuple(items))


Q0 = {"key": "q0", "values": ["Red"]}
Q1 = {"key": "q1", "values": ["Apple"]}


@pytest.mark.parametrize(
    "ans",
    [
        parts(),
        parts(Q0, Q1, {"key": "q9", "values": ["x"]}),
        parts(Q0, Q0, Q1),
        parts({"key": "q0", "values": ["Red", "Blue"]}, Q1),
        parts({"key": "q0", "values": [], "text": "pink"}, Q1),
        parts({"key": "q0", "values": ["Pink"]}, Q1),
        parts(Q0),
        parts(Q0, {"key": "q1", "values": []}),
        parts(Q0, {"key": "q1", "values": "Apple"}),
        parts("q0", Q1),
    ],
)
def test_question_answers_are_validated(env, ans) -> None:
    refused("bad_request", asking(env, "waiting_input", question=QUESTION), ans)
    assert env.harness.answers == []


def test_a_question_takes_labels_values_and_text(env) -> None:
    rec = asking(env, "waiting_input", question=QUESTION)
    secret = "sk-ant-" + "a" * 30
    ans = parts(
        {"key": "q0", "values": ["r"]},
        {"key": "q1", "values": [], "text": "plum " + "x" * 200},
        {"key": "q2", "text": secret},
    )
    agents.answer(rec.key, ans, actor=PERSON, expect_since=rec.state_since)
    (event,) = [e for e in map(json.loads, env.journal()) if e["name"] == "agent.answered"]
    assert event["data"]["what"] == "question" and "choice" not in event["data"]
    assert secret not in json.dumps(event)
    assert max(len(label) for label in event["data"]["labels"]) == 80


def test_busy_while_another_answer_is_typed(env) -> None:
    rec = asking(env)
    with _lock(rec):
        refused("busy", rec)
    assert env.harness.answers == []


def test_a_harness_without_the_cap(env) -> None:
    env.harness.caps = frozenset()
    refused("unsupported", asking(env))


def test_hooks_that_moved_on_first_win(env) -> None:
    rec = asking(env)

    def answer(current, ans):
        env.clock.advance(1)
        env.ctx.store.set_state(current.key, "done", source="hook", event="Stop")

    env.harness.answer = answer
    assert agents.answer(rec, YES, actor=PERSON, expect_since=rec.state_since).state == "done"


@pytest.mark.parametrize(("task", "state"), [("", "idle"), ("fix it", "working")])
def test_a_screen_question(env, task, state) -> None:
    question = Question("screen", (QuestionPart("q0", "Trust?", options=COLOURS),))
    rec = asking(env, "waiting_input", question=question, task=task)
    ans = parts({"key": "q0", "values": ["Red"]})
    assert agents.answer(rec, ans, actor=PERSON, expect_since=rec.state_since).state == state
