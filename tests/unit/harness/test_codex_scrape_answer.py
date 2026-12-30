"""Codex's screen: dialogs, limits and answering them."""

from __future__ import annotations

from typing import Any

import pytest

from agentctl_core.harness.codex import HARNESS, scrape
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.model.types import (
    Agent,
    Answer,
    Option,
    PaneText,
    Permission,
    Question,
    QuestionPart,
    TmuxLoc,
)
from agentctl_core.testing.menus import MenuPane
from agentctl_core.tmux import server as tmux

HOOKS_REVIEW = """Hooks need review
› 1. Review hooks
  2. Trust all and continue
  3. Continue without trusting
"""
PERMISSION = """Would you like to run the following command?
  $ touch probe
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for this command (p)
  3. No, and tell Codex what to do differently (esc)
"""
MENU = (
    "Yes, proceed (y)",
    "Yes, and don't ask again for this command (p)",
    "No, and tell Codex what to do differently (esc)",
)


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(scrape, "clock", fake)
    return fake


def record(state: str = "working", **fields: Any) -> Agent:
    values: dict = {"transcript_path": "/home/alice/rollout.jsonl", **fields}
    return Agent(
        key="codex-0123456789ab",
        host="box1",
        kind="codex",
        state=state,
        tmux=TmuxLoc(socket="actl-fake.sock", pane_id="%0"),
        **values,
    )


def look(text: str, rec: Agent) -> Any:
    return HARNESS.scrape(PaneText(text=text), rec)


def test_hook_review_before_the_first_hook() -> None:
    patch = look(HOOKS_REVIEW, record("idle", transcript_path=None, session_id="abc"))
    assert patch.state == "waiting_input"
    question = patch.fields["question"]
    assert question.kind == "screen" and question.id == "hooks-review"
    assert len(question.parts[0].options) == 3
    stored = record("waiting_input", transcript_path=None, question=question)
    assert look(HOOKS_REVIEW, stored) is None
    gone = look("› \n", stored)
    assert gone.state == "idle"


def test_permission_options_come_from_the_screen(clock: FakeClock) -> None:
    rec = record("needs_permission", state_since=iso(clock.now()), permission=Permission("x"))
    options = look(PERMISSION, rec).fields["permission"].options
    assert [o.label for o in options] == list(MENU)
    assert look(PERMISSION, record("needs_permission", permission=Permission("x", options))) is None


def test_limit() -> None:
    patch = look("You've hit your usage limit. Try again in 2 hours.\n", record())
    assert patch.state == "limited" and patch.fields["limit"].reset_at


def test_a_prompt_dismissed_by_hand(clock: FakeClock) -> None:
    fresh = record("needs_permission", state_since=iso(clock.now()))
    old = record("needs_permission", state_since=iso(clock.now() - 10))
    assert look("Working (3s • esc to interrupt)\n", fresh) is None
    assert look("Working (3s • esc to interrupt)\n", old).state == "working"
    assert look("Interrupted.\n\n› Ask Codex to do anything\n", old).state == "idle"
    codex_asks = record(
        "waiting_input", question=Question("codex", ()), state_since=old.state_since
    )
    assert look("› Ask Codex to do anything\n", codex_asks) is None


def pane(monkeypatch: pytest.MonkeyPatch, *menus: tuple[str, ...]) -> MenuPane:
    fake = MenuPane(*menus, style="codex")
    fake.screen = "› Ask Codex to do anything\n"
    monkeypatch.setattr(tmux, "server_for", lambda rec: fake)
    return fake


def test_permission_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = pane(monkeypatch, MENU)
    HARNESS.answer(record("needs_permission"), Answer(choice="2", label=MENU[1]))
    assert fake.keys == [("Down",), ("Enter",)]


def test_a_wrong_pair_presses_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = pane(monkeypatch, MENU)
    with pytest.raises(Refused) as refused:
        HARNESS.answer(record("needs_permission"), Answer(choice="3", label=MENU[1]))
    assert refused.value.code == "stale" and fake.keys == []


def test_an_answer_that_did_not_take(monkeypatch: pytest.MonkeyPatch) -> None:
    pane(monkeypatch, MENU, MENU)
    with pytest.raises(HarnessError, match="did not take"):
        HARNESS.answer(record("needs_permission"), Answer(choice="1", label=MENU[0]))


def test_screen_question(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = pane(monkeypatch, ("Review hooks", "Trust all and continue"))
    question = Question("screen", (QuestionPart("q0", "Hooks"),))
    answer = Answer(parts=({"key": "q0", "values": ["Trust all and continue"]},))
    HARNESS.answer(record("waiting_input", question=question), answer)
    assert fake.keys == [("Down",), ("Enter",)]


def codex_question(*texts: str) -> Question:
    options = (Option(1, "Red"), Option(2, "Pear"))
    parts = tuple(QuestionPart(f"q{i}", t, options=options) for i, t in enumerate(texts))
    return Question("codex", parts)


def test_a_question_is_answered_with_a_message(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = pane(monkeypatch)
    one = record("waiting_input", question=codex_question("Which colour?"))
    HARNESS.answer(one, Answer(parts=({"key": "q0", "values": ["Red"], "text": "dark"},)))
    two = record("waiting_input", question=codex_question("Which colour?", "Which fruit?"))
    parts = ({"key": "q1", "values": ["Pear"]}, {"key": "q0", "values": ["Red"]})
    HARNESS.answer(two, Answer(parts=parts))
    assert [text for _, text in fake.sent] == [
        "Red, dark",
        "Which colour?: Red\nWhich fruit?: Pear",
    ]
    assert fake.keys == [("Enter",), ("Enter",)]


def test_nothing_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    pane(monkeypatch)
    with pytest.raises(Refused) as refused:
        HARNESS.answer(record("working"), Answer(choice="1", label="Yes"))
    assert refused.value.code == "stale"
