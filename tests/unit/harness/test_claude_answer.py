"""The answer driven against a fake pane that shows Claude shaped menus and reacts to keys."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from agentctl_core.harness.claude import HARNESS, questions
from agentctl_core.harness.claude import answer as answering
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.model.types import Agent, Answer, Question, QuestionPart, TmuxLoc
from agentctl_core.testing.menus import MenuPane
from agentctl_core.tmux import server as tmux

PERMISSION = ["Yes", "Yes, and don't ask again for touch commands", "Yes, and switch to auto", "No"]


@pytest.fixture
def pane(monkeypatch: pytest.MonkeyPatch) -> Callable[..., MenuPane]:
    monkeypatch.setattr(answering, "clock", FakeClock(start=0))

    def install(*menus: list[str], **options: object) -> MenuPane:
        def choose(label: str) -> None:
            fake.chosen.append(label)
            # The first Enter on the typing entry opens its input row: the tab stays.
            if label.startswith("Type something") and not fake.sent:
                fake.position -= 1
                fake.focus = [e.label for e in fake.entries].index(label)

        fake = MenuPane(*menus, on_choose=choose, **options)
        fake.chosen = []
        monkeypatch.setattr(tmux, "server_for", lambda rec: fake)
        return fake

    return install


def record(state: str, question: Question | None = None) -> Agent:
    return Agent(
        key="claude-0123456789ab",
        host="box1",
        kind="claude",
        state=state,
        question=question,
        tmux=TmuxLoc("/tmp/x.sock", pane_id="%0"),
    )


def parts(*values: list[str] | str) -> Answer:
    out = []
    for number, value in enumerate(values):
        key = {"text": value, "values": []} if isinstance(value, str) else {"values": value}
        out.append({"key": f"q{number}", **key})
    return Answer(parts=tuple(out))


def asked(*specs: tuple[list[str], bool]) -> Question:
    return questions.from_ask(
        {
            "questions": [
                {"question": "Which?", "options": [{"label": x} for x in labels], "multiSelect": m}
                for labels, m in specs
            ]
        }
    )


def test_permission_by_number_and_label(pane) -> None:
    fake = pane(PERMISSION)
    HARNESS.answer(record("needs_permission"), Answer(choice="2", label=PERMISSION[1]))
    assert fake.chosen == [PERMISSION[1]]


@pytest.mark.parametrize("choice", ["1", "3"])
def test_a_label_that_is_not_at_that_number(pane, choice: str) -> None:
    fake = pane(PERMISSION)
    with pytest.raises(Refused) as refused:
        HARNESS.answer(record("needs_permission"), Answer(choice=choice, label="No"))
    assert refused.value.code == "stale" and fake.keys == []


@pytest.mark.parametrize("bad", [Answer(choice="1"), Answer(label="Yes"), Answer("x", "Yes")])
def test_number_and_label_are_both_needed(pane, bad: Answer) -> None:
    fake = pane(PERMISSION)
    with pytest.raises(Refused):
        HARNESS.answer(record("needs_permission"), bad)
    assert fake.keys == []


def test_an_answer_that_did_not_take(pane) -> None:
    pane(PERMISSION, PERMISSION)
    with pytest.raises(HarnessError, match="did not take"):
        HARNESS.answer(record("needs_permission"), Answer(choice="1", label="Yes"))


def test_trust_dialog(pane) -> None:
    fake = pane(["No, exit", "Yes, I trust this folder"], style="trust")
    options = questions.from_ask(
        {
            "questions": [
                {"options": [{"label": x} for x in ("No, exit", "Yes, I trust this folder")]}
            ]
        }
    )
    question = Question("screen", (QuestionPart("q0", "Trust?", options=options.parts[0].options),))
    HARNESS.answer(record("waiting_input", question), parts(["Yes, I trust this folder"]))
    assert fake.chosen == ["Yes, I trust this folder"]


def test_one_single_question_has_no_submit_tab(pane) -> None:
    fake = pane(["Red", "Blue", "Type something"])
    HARNESS.answer(record("waiting_input", asked((["Red", "Blue"], False))), parts(["Blue"]))
    assert fake.chosen == ["Blue"]


def test_single_then_multi_then_submit(pane) -> None:
    fake = pane(
        ["Red", "Blue", "Type something"],
        ["[ ] Apple", "[ ] Pear", "[ ] Plum"],
        ["Submit answers", "Cancel"],
    )
    question = asked((["Red", "Blue"], False), (["Apple", "Pear", "Plum"], True))
    HARNESS.answer(record("waiting_input", question), parts(["Blue"], ["Apple", "Plum"]))
    assert [e.checked for e in fake.menus[1]] == [True, False, True]
    assert fake.chosen == ["Blue", "Submit answers"]


def test_typed_text(pane) -> None:
    fake = pane(
        ["Red", "Blue", "Type something else"], ["Big", "Small"], ["Submit answers", "Cancel"]
    )
    question = asked((["Red", "Blue"], False), (["Big", "Small"], False))
    HARNESS.answer(record("waiting_input", question), parts("teal", ["Small"]))
    assert [text for _, text in fake.sent] == ["teal"]
    assert fake.chosen == ["Type something else"] * 2 + ["Small", "Submit answers"]


@pytest.mark.parametrize(
    "ans", [Answer(), parts(["Red"]), parts(["Red"], []), parts(["Red"], "typed")]
)
def test_nothing_is_typed_for_half_an_answer(pane, ans: Answer) -> None:
    fake = pane(["Red"])
    question = asked((["Red"], False), (["Apple"], True))
    with pytest.raises(Refused):
        HARNESS.answer(record("waiting_input", question), ans)
    assert fake.keys == [] and fake.sent == []


def test_the_dialog_is_gone(pane) -> None:
    fake = pane()
    with pytest.raises(Refused) as refused:
        HARNESS.answer(record("waiting_input", asked((["Red"], False))), parts(["Red"]))
    assert refused.value.code == "stale" and fake.keys == []


@pytest.mark.parametrize("state", ["working", "waiting_input", "dead"])
def test_nothing_asked(pane, state: str) -> None:
    fake = pane(PERMISSION)
    with pytest.raises(Refused) as refused:
        HARNESS.answer(record(state), Answer(choice="1", label="Yes"))
    assert refused.value.code == "stale" and fake.keys == []
