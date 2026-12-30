"""Answering Claude's menus on its pane: permission prompts, screen menus and question dialogs."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from agentctl_core.harness import prompts, screen
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Agent, Answer, QuestionPart

clock: Clock = SystemClock()  # replaced in tests
SUBMIT = "Submit answers"
OWN_TEXT = re.compile(r"(Type something|Type your own|Other)\b")
# Between two parts: the next tab must be drawn, or a part with the same labels as the one just
# answered would be read from the old screen. Also before the Enter that sends typed text.
TAB_PAUSE_S = 0.5


def answer(rec: Agent, ans: Answer) -> None:
    if prompts.answer_menu(rec, ans, clock, "Claude"):
        return
    if rec.state == "waiting_input" and rec.question is not None and rec.question.kind == "claude":
        _dialog(rec, ans, rec.question.parts)
    else:
        raise Refused("stale", "Claude is not asking anything")


def _values(ans: Answer, key: str) -> tuple[list[str], str]:
    """(chosen values, typed text) of one part of the answer."""
    part = next((p for p in ans.parts if p.get("key") == key), {})
    return [str(v) for v in part.get("values") or ()], str(part.get("text") or "")


def _write(driver: Any, part: QuestionPart, text: str, want: prompts.Want) -> screen.Menu:
    offered = [o.label for o in part.options]
    entries = driver.menu(want).entries
    label = next(
        (e.label for e in entries if e.label not in offered and OWN_TEXT.match(e.label)), None
    )
    if label is None:
        raise Refused("stale", "the dialog has no entry for a typed answer")
    menu = driver.choose(label, want)
    driver.type_text(text)
    clock.sleep(TAB_PAUSE_S)  # an Enter right after the text can be swallowed
    driver.press("Enter")
    return menu


def _dialog(rec: Agent, ans: Answer, parts: Sequence[QuestionPart]) -> None:
    if not parts:
        raise Refused("unsupported", "this question has to be answered in the terminal")
    # Everything is checked before the first key: a dialog half answered is worse than none.
    for part in parts:
        values, text = _values(ans, part.key)
        if not values and not text:
            raise Refused("bad_request", f"{part.key}: no answer")
        if part.multi and text:
            raise Refused("bad_request", f"{part.key}: typed text works only for a single choice")
    driver = prompts.driver(rec, clock)
    for number, part in enumerate(parts):
        if number:
            clock.sleep(TAB_PAUSE_S)
        values, text = _values(ans, part.key)
        want = prompts.shows([o.label for o in part.options])
        if part.multi:
            menu = driver.set_ticks(set(values), want)
            driver.press("Right")
        elif text:
            menu = _write(driver, part, text, want)
        else:
            menu = driver.choose(values[0], want)
    if len(parts) > 1 or any(p.multi for p in parts):
        menu = driver.choose(SUBMIT, prompts.shows([SUBMIT]))
    prompts.taken(driver, menu, "Claude")
