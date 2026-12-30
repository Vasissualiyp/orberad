"""Synthetic screens in the shape of Claude Code's: each rule of the screen reader once."""

from __future__ import annotations

from dataclasses import replace

import pytest

from agentctl_core.harness.claude import HARNESS, questions, scrape
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.model.types import Agent, PaneText, Permission

NOW = 1_900_000_000.0
HINT = "Enter to select · ↑/↓ to navigate · Esc to cancel"
PROMPT = "● All done.\n\n╭────────╮\n│ ❯      │\n╰────────╯\n  ? for shortcuts"
SPINNER = "✻ Thinking… (esc to interrupt)\n" + PROMPT
TRUST = (
    "Do you trust the files in this folder?\n\n❯ No, exit\n  Yes, I trust this folder\n\n"
    "Enter to confirm · Esc to cancel"
)
PERMISSION = (
    "Bash command\n  touch a\nDo you want to proceed?\n❯ 1. Yes\n"
    "  2. Yes, and don't ask again for touch commands\n  3. Yes, and switch to auto mode\n"
    "  4. No\n\nEsc to cancel"
)


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scrape, "clock", FakeClock(start=NOW))


def record(state: str = "working", age: float = 10, **fields: object) -> Agent:
    values = {
        "transcript_path": "/home/alice/t.jsonl",
        "state_since": iso(NOW - age),
        "last_event_at": iso(NOW - age),
        **fields,
    }
    return Agent(key="claude-0123456789ab", host="box1", kind="claude", state=state, **values)


def read(screen: str, rec: Agent):
    return HARNESS.scrape(PaneText(screen), rec)


def test_trust_dialog_before_the_first_hook() -> None:
    rec = record("idle", transcript_path=None, session_id="11111111")
    patch = read(TRUST, rec)
    question = patch.fields["question"]
    assert (patch.state, question.kind, question.id) == ("waiting_input", "screen", "trust")
    assert [o.label for o in question.parts[0].options] == ["No, exit", "Yes, I trust this folder"]
    assert patch.fields["attention"].startswith("Claude asks: ")
    again = replace(rec, state="waiting_input", question=question)
    assert read(TRUST, again) is None


def test_another_early_menu() -> None:
    patch = read("Select login method\n❯ 1. Account\n  2. API key\n", record(transcript_path=None))
    assert patch.fields["question"].id == "menu"


def test_usage_limit() -> None:
    patch = read("You've hit your usage limit · resets 3pm\n" + PROMPT, record())
    assert patch.state == "limited"
    assert patch.fields["limit"].reset_at > NOW
    assert read("You've hit your usage limit\n" + PROMPT, record("limited")) is None


def test_login_expired() -> None:
    patch = read("Invalid API key · Please run /login\n" + PROMPT, record())
    assert (patch.state, patch.fields["error_kind"]) == ("error", "auth")


@pytest.mark.parametrize(("task", "state"), [("", "idle"), ("fix it", "working")])
def test_a_screen_menu_that_is_gone(task: str, state: str) -> None:
    question = read(TRUST, record(transcript_path=None)).fields["question"]
    rec = record("waiting_input", question=question, task=task)
    assert read(PROMPT, rec).state == state
    assert read(TRUST, rec) is None


ASKED = questions.from_ask({"questions": [{"question": "Which?", "options": [{"label": "Red"}]}]})


@pytest.mark.parametrize(
    "rec",
    [record("needs_permission"), record("waiting_input", question=ASKED)],
    ids=["permission", "question"],
)
def test_dismissed_or_answered_by_hand(rec: Agent) -> None:
    assert read(PROMPT, rec).state == "idle"  # Esc
    assert read(SPINNER, rec).state == "working"  # approved in the terminal
    assert read("some output", rec) is None
    young = replace(rec, state_since=iso(NOW - 2))
    assert read(PROMPT, young) is None


def test_a_dialog_still_there() -> None:
    menu = "Which?\n❯ 1. Red\n  2. Type something\n\n" + HINT
    assert read(menu, record("waiting_input", question=ASKED)) is None


def test_permission_options() -> None:
    asked = Permission(text="Bash: touch a", id="abc")
    patch = read(PERMISSION, record("needs_permission", permission=asked))
    permission = patch.fields["permission"]
    assert patch.state is None and permission.id == "abc"
    assert [o.n for o in permission.options] == [1, 2, 3, 4]
    assert permission.options[3].label == "No"
    assert read(PERMISSION, record("needs_permission", permission=permission)) is None
    patch = read(PERMISSION, record("needs_permission", attention="Claude needs permission"))
    assert patch.fields["permission"].text == "Claude needs permission"


def test_background_footer() -> None:
    patch = read(PROMPT + " · 2 shells", record("done"))
    assert "2 shells" in patch.fields["background"] and patch.state is None
    assert read(PROMPT, record("done", background="2 shells")).fields["background"] == ""
    assert read(PROMPT, record("done")) is None
    assert read(PROMPT + " · 2 shells", record("idle")) is None


def test_lost_stop() -> None:
    assert read(PROMPT, record(age=8)).state == "idle"  # Esc sends no hook
    assert read(PROMPT, record(age=5)) is None
    assert read(SPINNER, record(age=200)) is None
    patch = read(PROMPT + " · 1 shell", record(age=200))
    assert patch.state is None and "1 shell" in patch.fields["background"]


def test_prose_and_dead_records() -> None:
    assert read("I approved the plan.\n" + PROMPT, record(age=3)) is None
    assert read(TRUST, record("dead", transcript_path=None)) is None
    assert HARNESS.scrape(PaneText(TRUST), None) is None


def test_the_weekly_usage_notice_is_not_a_limit() -> None:
    footer = (
        "\n  alice@box1 demo-project\n  You've used 76% of your weekly limit\n  ⏸ manual mode on"
    )
    patch = read(PROMPT + footer, record(age=8))
    assert patch.state == "idle" and "limit" not in patch.fields


def test_a_wrapped_option_is_stored_joined() -> None:
    label = "Yes, and always allow access to /home/alice/src/demo-project-and-more from"
    text = (
        f"Do you want to proceed?\n ❯ 1. Yes\n   2. {label}\n      this project\n   3. No\n\n"
        "Esc to cancel"
    )
    patch = HARNESS.scrape(PaneText(text, cols=80), record("needs_permission"))
    assert patch.fields["permission"].options[1].label == f"{label} this project"
    assert patch.fields["permission"].options[1].description == ""
