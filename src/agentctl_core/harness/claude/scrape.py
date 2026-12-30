"""What Claude's screen says that its hooks cannot: the shared rules, then its background footer and
a lost Stop."""

from __future__ import annotations

import re

from agentctl_core.harness import prompts, screen
from agentctl_core.kernel import clock as clocks
from agentctl_core.kernel.text import strip_ansi
from agentctl_core.model.types import Agent, PaneText, Patch

TRUST_LABEL = "Yes, I trust this folder"
# Esc or "No" sends no hook; while it works Claude always shows a spinner or "esc to interrupt".
QUIET_S = 6.0

_BG_FOOTER = re.compile(
    r"·\s*(\d+)\s+(shells?|background tasks?|monitors?|bash(?:es)?)\b"
    r"|\b(\d+)\s+(monitors?)\s+(?:still\s+)?running",
    re.I,
)
_SUBAGENT = re.compile(r"^\s*◯\s+(\S.*?)\s{2,}\d+[hms]\b")
_WAITING_AGENTS = re.compile(r"waiting for (\d+) background agents? to finish", re.I)

clock: clocks.Clock = clocks.SystemClock()  # replaced in tests


def _qid(menu: screen.Menu) -> str:
    return "trust" if menu.find(TRUST_LABEL) is not None else "menu"


def background_footer(text: str) -> str:
    """What a Claude at its prompt still runs, from its footer; "" when nothing or unknown."""
    if not screen.idle_prompt(text):
        return ""
    found = []
    for line in strip_ansi(text).rstrip().split("\n")[-10:]:
        if match := _SUBAGENT.match(line):
            found.append(" ".join(match[1].split()))
        elif match := _BG_FOOTER.search(line):
            found.append(f"{match[1] or match[3]} {match[2] or match[4]}".lower())
        elif match := _WAITING_AGENTS.search(line):
            found.append(f"{match[1]} background agent" + ("" if match[1] == "1" else "s"))
    return " · ".join(dict.fromkeys(found))[:200]


def _background(text: str, rec: Agent) -> Patch | None:
    footer = background_footer(text)
    return prompts.patch(background=footer) if footer != rec.background else None


def scrape(pane: PaneText, rec: Agent) -> Patch | None:
    if rec.state == "dead":
        return None
    text, now = strip_ansi(pane.text), clock.now()
    found = prompts.scrape("claude", "Claude", text, rec, now=now, qid=_qid, width=pane.cols)
    if found is not None or rec.state not in ("done", "working"):
        return found
    if rec.state == "done" and screen.idle_prompt(text):
        return _background(text, rec)
    quiet = rec.state == "working" and now - clocks.parse(rec.last_event_at) > QUIET_S
    if quiet and screen.idle_prompt(text) and not screen.spinner(text):
        if background_footer(text):
            return _background(text, rec)
        return prompts.patch("idle")
    return None
