"""What Codex's screen says that its hooks cannot, and typing into it."""

from __future__ import annotations

from agentctl_core.harness import prompts, screen
from agentctl_core.kernel import text as texts
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Agent, Answer, PaneText, Patch

ENTER_PAUSE_S = 0.3

clock: Clock = SystemClock()  # replaced in tests


def _qid(menu: screen.Menu) -> str:
    return "hooks-review" if any(e.label.startswith("Trust all") for e in menu.entries) else "menu"


def scrape(pane: PaneText, rec: Agent) -> Patch | None:
    text = texts.strip_ansi(pane.text)
    return prompts.scrape("codex", "Codex", text, rec, now=clock.now(), qid=_qid, width=pane.cols)


def submit(rec: Agent, text: str) -> None:
    prompts.type_in(rec, text, clock, ENTER_PAUSE_S)


def _message(rec: Agent, answer: Answer) -> str:
    """The answers to a question that has no dialog, as the message that gives them."""
    given = {part.get("key"): part for part in answer.parts}
    lines = []
    for part in rec.question.parts:
        reply = given.get(part.key)
        if reply is None:
            continue
        words = [*reply.get("values", ()), reply.get("text")]
        lines.append((part.text, ", ".join(str(w) for w in words if w)))
    if not any(said for _, said in lines):
        raise Refused("bad_request", "the answer is empty")
    if len(rec.question.parts) == 1:
        return lines[0][1]
    return "\n".join(f"{asked}: {said}" for asked, said in lines)


def answer(rec: Agent, ans: Answer) -> None:
    if prompts.answer_menu(rec, ans, clock, "Codex"):
        return
    if rec.state == "waiting_input" and rec.question and rec.question.kind == "codex":
        submit(rec, _message(rec, ans))
    else:
        raise Refused("stale", "Codex is not asking anything")
