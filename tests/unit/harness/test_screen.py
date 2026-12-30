import time
from dataclasses import replace

import pytest

from agentctl_core.harness import prompts, screen
from agentctl_core.harness.claude.scrape import background_footer
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import HarnessError, Refused, TmuxError
from agentctl_core.testing.menus import MenuPane

PERMISSION = """\
● Bash(touch demo)

────────────────────────────────────────
 Bash command
   touch demo
   Create a file

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for touch commands in /home/alice/src/demo-project
   3. Yes, and switch to auto mode
   4. No
"""

CODEX = """\
  Would you like to run the following command?

  $ touch demo

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for this command (p)
  3. No, and tell Codex what to do differently (esc)
"""

TRUST = """\
 Do you trust the files in this folder?

 /home/alice/src/demo-project

 ❯ No, exit
   Yes, I trust this folder

 Enter to confirm · Esc to cancel
"""

QUESTION = """\
Ask  Colour ✔  Fruits  Submit

Which colour?

❯ 1. Red
     A warm colour
  2. Blue
     A cold colour

     like the sea
  3. Type something.
────────────────────
  4. Chat about this

Enter to select · Tab/Arrow keys to navigate · Esc to cancel
"""

MULTI = """\
│ Which fruits?
│
│ ❯ 1. [ ] Apple
│   2. [✔] Pear
│   3. [ ] Plum
│     Submit
│
│ Enter to select · ↑/↓ to navigate · Esc to cancel
"""

PROMPT_BOX = "────────────\n❯ \n────────────\n  ⏵⏵ auto mode on (shift+tab to cycle)"


def read(text: str) -> screen.Menu:
    menu = screen.read_menu(text)
    assert menu is not None
    return menu


def test_claude_permission_menu() -> None:
    menu = read(PERMISSION)
    assert [e.n for e in menu.entries] == [1, 2, 3, 4]
    assert menu.labels()[2] == "Yes, and switch to auto mode" and menu.focus() == 0
    assert menu.title == "Do you want to proceed?"
    options = prompts.permission_options(menu)
    assert [(o.n, o.label) for o in options][3] == (4, "No")


def test_codex_menu_keeps_the_key_hints() -> None:
    menu = read(CODEX)
    assert [label[-3:] for label in menu.labels()] == ["(y)", "(p)", "sc)"]
    assert menu.focus() == 0


def test_trust_dialog_has_no_numbers() -> None:
    menu = read(TRUST)
    assert menu.labels() == ("No, exit", "Yes, I trust this folder")
    assert [e.n for e in menu.entries] == [None, None] and menu.focus() == 0
    assert "Esc to cancel" in menu.hint
    question = prompts.screen_question(menu, qid="trust")
    assert (question.kind, question.id) == ("screen", "trust")
    assert [o.n for o in question.parts[0].options] == [1, 2]


def test_question_dialog_with_descriptions_and_tabs() -> None:
    menu = read(QUESTION)
    assert menu.labels() == ("Red", "Blue", "Type something.", "Chat about this")
    assert menu.entries[1].description == "A cold colour like the sea"
    assert menu.title == "Which colour?"
    assert menu.tabs == ("Ask", "Colour ✔", "Fruits", "Submit")


def test_multi_select_in_a_box() -> None:
    menu = read(MULTI)
    assert [(e.label, e.checked, e.n) for e in menu.entries] == [
        ("Apple", False, 1),
        ("Pear", True, 2),
        ("Plum", False, 3),
        ("Submit", None, None),
    ]


def test_a_menu_whose_top_scrolled_away_still_reads() -> None:
    lines = QUESTION.split("\n")[4:]
    assert read("\n".join(lines)).labels()[0] == "Red"


@pytest.mark.parametrize(
    "text",
    [
        "I did:\n\n1. first point\n2. second point\n\n" + PROMPT_BOX,
        "1. first point\n2. second point",
        "❯ 1. do this\n  2. and that\n\n● Done.\n\n" + PROMPT_BOX,
        PROMPT_BOX,
        "❯ first line\n  second line\n────────\n  ? for shortcuts",
    ],
)
def test_prose_is_not_a_menu(text: str) -> None:
    assert screen.read_menu(text) is None


def test_limits_count_only_in_the_last_lines() -> None:
    text = "You've hit your session limit · resets 3pm"
    now = time.mktime((2030, 5, 6, 10, 0, 0, 0, 0, -1))
    limit = screen.limit_of("claude", text, now)
    assert limit and "session limit" in limit.text
    assert time.localtime(limit.reset_at)[2:5] == (6, 15, 0)
    later = screen.reset_hint("resets 3pm", time.mktime((2030, 5, 6, 16, 0, 0, 0, 0, -1)))
    assert time.localtime(later)[2:5] == (7, 15, 0)
    assert screen.reset_hint("try again in 2 hours", now) == now + 7200
    assert screen.reset_hint("nothing", now) is None
    assert screen.limit_of("claude", text + "\nmore" * 8, now) is None


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("claude", "API Error: 429 rate_limit_error"),
        ("codex", "■ Rate limit exceeded. Try again later."),
        ("codex", "error: usage_limit_exceeded"),
        ("opencode", "Rate limit exceeded"),
        ("opencode", "insufficient_quota: You exceeded your current quota"),
    ],
)
def test_limit_wordings(kind: str, text: str) -> None:
    assert screen.limit_of(kind, text, 0.0) is not None
    prose = "I will add a rate limit to the API so that users are limited"
    assert screen.limit_of(kind, prose, 0.0) is None


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("claude", "API Error: 401 · Please run /login"),
        ("codex", "Your access token has expired. Please log in again."),
        ("opencode", "Invalid API key"),
    ],
)
def test_auth_errors(kind: str, text: str) -> None:
    assert screen.auth_error(kind, text)
    assert not screen.auth_error(kind, "all fine")


def test_background_footer_only_at_an_idle_prompt() -> None:
    footer = PROMPT_BOX + " · 2 shells"
    assert background_footer(footer) == "2 shells"
    waiting = "✻ Waiting for 1 background agent to finish\n" + PROMPT_BOX
    assert background_footer(waiting) == "1 background agent"
    assert background_footer(PERMISSION + " · 2 shells") == ""
    assert background_footer("working · 2 shells") == ""


def test_idle_prompt_and_spinner() -> None:
    assert screen.idle_prompt(PROMPT_BOX)
    assert not screen.idle_prompt(TRUST)
    assert screen.idle_prompt("› Find and fix a bug", "codex")
    assert not screen.idle_prompt(CODEX, "codex")
    assert screen.spinner("✶ Marinating… (1m 57s · esc to interrupt)")
    assert screen.spinner("• Working (3s)", "codex")
    assert not screen.spinner(PROMPT_BOX)


def test_attention_line_drops_chrome() -> None:
    text = "Which file should I edit?\n  a.py or b.py\n\n──────\n❯ \n──────\n  ⏵⏵ auto mode on"
    assert screen.attention_line(text) == "Which file should I edit? a.py or b.py"


def driver(pane: MenuPane, **more) -> screen.Driver:
    return screen.Driver(pane, "%0", clock=FakeClock(), **more)


def test_driver_moves_and_verifies() -> None:
    chosen: list[str] = []
    pane = MenuPane(["Red", "Blue", "Green"], on_choose=chosen.append)
    d = driver(pane)
    d.move_to("Green")
    d.move_to("Blue")
    assert pane.keys == [("Down",), ("Down",), ("Up",)]
    answered = d.choose("Blue")
    assert chosen == ["Blue"] and d.gone(answered)


def test_driver_refuses_what_it_cannot_see() -> None:
    pane = MenuPane(["Red", "Blue"])
    with pytest.raises(Refused) as caught:
        driver(pane).choose("Pink")
    assert caught.value.code == "stale" and pane.keys == []
    assert not driver(pane).gone(driver(pane).menu())
    with pytest.raises(Refused):
        driver(MenuPane()).menu()


def test_the_next_prompt_with_the_same_labels_is_another_dialog() -> None:
    titles = ("Bash command: ls", "Bash command: rm -r build")
    pane = MenuPane(["Yes", "No"], ["Yes", "No"], titles=titles)
    d = driver(pane)
    assert d.gone(d.choose("Yes"))  # taken: the screen shows the next prompt
    assert pane.keys == [("Enter",)]  # and nothing is pressed again
    same = MenuPane(["Yes", "No"], ["Yes", "No"])
    assert not driver(same).gone(driver(same).choose("Yes"))


def test_driver_matches_number_and_label() -> None:
    pane = MenuPane(["Yes", "Yes", "No"])
    menu = driver(pane).choose("Yes", n=2)
    assert pane.keys == [("Down",), ("Enter",)] and menu.find("Yes", 2) == 1
    with pytest.raises(Refused):
        driver(MenuPane(["Yes", "No"])).choose("Yes", n=2)


def test_driver_waits_for_a_late_redraw() -> None:
    pane = MenuPane(["Red", "Blue"])
    pane.screens["%0"] = ["loading", "loading"]
    driver(pane).choose("Blue")
    assert pane.keys[-1] == ("Enter",)


def test_set_ticks_toggles_only_what_differs() -> None:
    pane = MenuPane(["[ ] Apple", "[✔] Pear", "[✔] Plum", "Submit"])
    menu = driver(pane).set_ticks({"Apple", "Plum"}, lambda m: m.find("Apple") is not None)
    assert [e.checked for e in menu.entries] == [True, False, True, None]
    assert pane.keys.count(("Enter",)) == 2


def test_ticks_that_do_not_land_submit_nothing() -> None:
    pane = MenuPane(["[ ] Apple", "[ ] Pear", "Submit"], stuck="Pear")
    with pytest.raises(HarnessError, match="nothing was submitted"):
        driver(pane).set_ticks({"Pear"}, lambda m: True)
    assert pane.position == 0


# 80 columns: the second label and its description wrap; "Yes" keeps a description of its own.
WRAPPED = """\
 Do you want to proceed?
 ❯ 1. Yes
      Only this time
   2. Yes, and always allow access to /home/alice/src/demo-project-and-more from
      this project
   3. No, and say what to do differently because this label is quite long as
      well
      The agent stops and waits for your next message, so that you can tell it
      what you want

 Esc to cancel
"""
ALLOW = "Yes, and always allow access to /home/alice/src/demo-project-and-more from this project"


def test_wrapped_labels_and_descriptions_are_joined_by_the_pane_width() -> None:
    menu = screen.read_menu(WRAPPED, width=80)
    assert menu.labels() == (
        "Yes",
        ALLOW,
        "No, and say what to do differently because this label is quite long as well",
    )
    assert [e.description for e in menu.entries] == [
        "Only this time",
        "",
        "The agent stops and waits for your next message, so that you can tell it what you want",
    ]
    assert read(WRAPPED).entries[1].description == "this project"  # no width: nothing to tell by
    assert screen.read_menu(WRAPPED, width=200).labels()[1] != ALLOW


def _allow(name: str) -> str:
    return f"   2. Yes, and always allow access to /home/alice/src/{name}"


@pytest.mark.parametrize(
    ("line", "rest"),
    [
        (_allow("demo-project-abcdefgh"), "from this project"),  # second real run: 75 + 1 + 4
        (_allow("demo-project-abcde from"), "this project"),  # first real run: 77 + 1 + 4
    ],
)
def test_a_wrap_keeps_a_right_margin_of_two_columns(line: str, rest: str) -> None:
    assert len(line) in (75, 77)
    said = "The agent stops and waits for your next message, so that you can tell it"
    text = (
        f" Do you want to proceed?\n ❯ 1. Yes\n      Only this time\n{line}\n      {rest}\n"
        f"   3. No\n      {said}\n      what you want\n\n Esc to cancel"
    )
    menu = screen.read_menu(text, width=80)
    assert menu.labels() == ("Yes", f"{line[6:]} {rest}", "No")
    descriptions = [e.description for e in menu.entries]
    assert descriptions[:2] == ["Only this time", ""]  # a short label's description stays one
    assert descriptions[2] == f"{said} what you want"  # and a wrapped description stays one


class NarrowPane(MenuPane):
    """An 80 column pane: the capture names its width."""

    def capture(self, pane_id: str, *, lines: int = 200, ansi: bool = False):
        return replace(super().capture(pane_id, lines=lines, ansi=ansi), cols=80)


def test_the_driver_finds_a_wrapped_label() -> None:
    pane = NarrowPane(["Yes", ALLOW.replace(" this project", "\n      this project"), "No"])
    menu = driver(pane).choose(ALLOW, n=2)
    assert pane.keys == [("Down",), ("Enter",)] and menu.labels()[1] == ALLOW


class ExitingPane(MenuPane):
    """Choosing ends the program: the pane is gone, and capturing it fails."""

    def capture(self, pane_id: str, *, lines: int = 200, ansi: bool = False):
        if not self.entries:
            raise TmuxError("no server running on actl-fake.sock")
        return super().capture(pane_id, lines=lines, ansi=ansi)


def test_a_pane_that_vanished_has_no_dialog_any_more() -> None:
    pane = ExitingPane(["No, exit", "Yes"], style="trust")
    d = driver(pane)
    assert d.gone(d.choose("No, exit"))
    with pytest.raises(TmuxError):  # before the keys it is a failure
        d.menu()
    pane.live["%0"] = object()  # the pane is there, so the error is something else
    with pytest.raises(TmuxError):
        d.gone(screen.Menu(()))


def test_the_weekly_usage_notice_and_the_footer_lines() -> None:
    notice = "You've used 76% of your weekly limit · resets 3pm"
    for mode in ("⏵⏵ auto mode on (shift+tab to cycle)", "⏸ manual mode on"):
        status = f"  alice@box1 demo-project (main)\n  {notice}\n  {mode}"
        text = f"● Done.\n────────\n❯ \n────────\n{status}"
        assert screen.limit_of("claude", text, 0.0) is None
        assert screen.idle_prompt(text)
