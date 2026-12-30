"""Claude Code's models, and switching a running agent through its /model picker.

`/model NAME`, and Enter in the picker, make the model the person's default for every new session
(they write ~/.claude/settings.json). So the picker is opened, the row is walked to with the arrow
keys, and `s` ("use this session only") is pressed, and only when the picker's own hint offers it.
With a conversation behind it Claude then asks "Switch model?"; the person asked for the switch, so
"Yes, switch to <the row's label>" is chosen through the menu driver, by its label.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import HarnessError, Refused, TmuxError
from agentctl_core.model.types import Agent, ModelInfo
from agentctl_core.tmux import server as tmux

ROWS = (("default", "Default"), ("opus", "Opus"), ("sonnet", "Sonnet"), ("haiku", "Haiku"))
STEPS = 24  # most arrow presses while looking for a row
PAUSE_S, SETTLE_S, WAIT_S = 0.1, 0.25, 3.0
SESSION_HINT = re.compile(r"\bs to use this session only\b", re.I)
_TITLE = re.compile(r"^\s*Select model\s*$", re.M)
_ASKS = re.compile(r"^\s*Switch model\?\s*$", re.M)
_ROW = re.compile(r"^\s{1,6}(?P<mark>[❯↑↓ ])\s*(?P<n>\d{1,2})\.\s+(?P<label>\S.*?)\s*$")
_RULE = re.compile(r"^\s*[─━▔]{20,}\s*$")
_FULL_ID = re.compile(r"(?:claude-)?([a-z]+)-(\d+)(?:-(\d+))?")

clock: Clock = SystemClock()  # replaced in tests


def models(settings: Mapping[str, Any]) -> tuple[ModelInfo, ...]:
    fixed = [ModelInfo(i, label, default=i == "default") for i, label in ROWS]
    return (*fixed, *(ModelInfo(i, i) for i in settings.get("models", ())))


def picker(text: str) -> tuple[list[str], str | None] | None:
    """(row labels, the highlighted one) of an open picker, else None."""
    if not _TITLE.search(text):
        return None
    rows, focus = [], None
    for line in text.splitlines():
        if found := _ROW.match(line):
            label = re.split(r"\s+✔|\s{2,}", found["label"])[0].strip()
            rows.append(label)
            focus = label if found["mark"] == "❯" else focus
    return (rows, focus) if rows else None


def draft(text: str) -> str | None:
    """What is typed in the prompt box, "" when it is empty, None when no box is seen."""
    lines = text.splitlines()
    rules = [i for i, line in enumerate(lines) if _RULE.match(line)]
    if len(rules) < 2:
        return None
    for line in lines[rules[-2] + 1 : rules[-1]]:
        if found := re.match(r"^\s*❯\s?(.*)$", line):
            return found[1].strip()
    return None


def matches(label: str, model: str) -> bool:
    """Whether a picker row stands for the model: an alias by its first word ("Opus 5.5" is
    `opus`), a full id by family and version ("Opus 5.6" is `opus-5-6`), else the label itself."""
    words, want = label.lower().split(), model.lower()
    if not words:
        return False
    if want in dict(ROWS) or want == "fable":
        return words[0] == want
    if found := _FULL_ID.fullmatch(want):
        version = found[2] + (f".{found[3]}" if found[3] else "")
        return words[:2] == [found[1], version]
    return label.lower() == want


def switch_model(rec: Agent, model: str) -> None:
    """Switch this session's model; HarnessError, with the picker closed again, when anything on
    the screen is not as expected. Returns only once Claude confirmed the switch."""
    from agentctl_core.harness import screen  # not loaded by the hook entry

    if rec.tmux is None or not rec.tmux.pane_id:
        raise TmuxError("the agent has no pane")
    server, pane = tmux.server_for(rec), rec.tmux.pane_id
    before = server.capture(pane, lines=60).text
    if screen.read_menu(before) is not None or not screen.idle_prompt(before):
        raise Refused("permission_pending", "the agent is not at its prompt")
    if draft(before) != "":
        raise Refused("busy", "the prompt box is not empty: send or clear it first")
    server.send_text(pane, "/model")
    clock.sleep(SETTLE_S)
    server.send_keys(pane, "Enter")
    text = _wait(server, pane, lambda t: picker(t) is not None)
    if text is None:
        _abort(server, pane, "the model picker did not open")
    if not SESSION_HINT.search(text):
        _abort(server, pane, "this Claude Code offers no switch for this session only", True)
    for _ in range(STEPS):  # to the top; never a digit (it chooses at once) and never Enter
        server.send_keys(pane, "Up")
        clock.sleep(PAUSE_S / 2)
    for _ in range(STEPS):
        clock.sleep(PAUSE_S)
        shown = picker(server.capture(pane, lines=60).text)
        if shown is None:
            _abort(server, pane, "the model picker closed unexpectedly")
        if shown[1] is not None and matches(shown[1], model):
            break
        server.send_keys(pane, "Down")
    else:
        _abort(server, pane, f"the model picker offers no {model}", True)
    server.send_keys(pane, "s")
    done = _wait(
        server, pane, lambda t: _asks(before, t) or (picker(t) is None and _confirmed(before, t))
    )
    if done is not None and _asks(before, done):
        done = _switch_anyway(server, pane, before, shown[1])
    if done is None:
        _abort(server, pane, "Claude did not confirm the switch for this session")


def _asks(before: str, text: str) -> bool:
    """Claude's "Switch model?" dialog is open (an old one in the scrollback does not count)."""
    return len(_ASKS.findall(text)) > len(_ASKS.findall(before))


def _switch_anyway(server: Any, pane: str, before: str, label: str) -> str | None:
    """Yes in Claude's "Switch model?" dialog, then its own words for exactly this row; None when
    the dialog or the answer is anything else."""
    from agentctl_core.harness import screen

    yes, said = f"Yes, switch to {label}", f"Set model to {label} for this session only"
    try:
        screen.Driver(server, pane, clock=clock).choose(yes, lambda m: m.find(yes) is not None)
    except (Refused, HarnessError):
        return None
    return _wait(
        server, pane, lambda t: not _asks(before, t) and t.count(said) > before.count(said)
    )


def _confirmed(before: str, text: str) -> bool:
    said = "for this session only"
    return text.count(said) > before.count(said) and "Set model to" in text


def _wait(server: Any, pane: str, ok: Any) -> str | None:
    waited = 0.0
    while waited <= WAIT_S:
        text = server.capture(pane, lines=60).text
        if ok(text):
            return text
        clock.sleep(SETTLE_S)
        waited += SETTLE_S
    return None


def _abort(server: Any, pane: str, why: str, unsupported: bool = False) -> None:
    """Escape out of the picker or the command list, never more: two Escapes at an empty prompt
    open Claude's rewind menu."""
    from agentctl_core.harness import screen

    for _ in range(2):
        try:
            text = server.capture(pane, lines=60).text
            if picker(text) is None and draft(text) == "" and screen.idle_prompt(text):
                break
            server.send_keys(pane, "Escape")
        except TmuxError:
            break
        clock.sleep(SETTLE_S)
    if unsupported:
        raise Refused("unsupported", why)
    raise HarnessError(why)
