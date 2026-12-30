"""The questions of Claude's AskUserQuestion dialog, as the record stores them."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentctl_core.harness import prompts
from agentctl_core.kernel import text
from agentctl_core.model.types import Option, Question, QuestionPart

ASKS = "Agent asks a question"
MAX_PARTS, MAX_OPTIONS = 4, 12
TEXT_CAP, TITLE_CAP, LABEL_CAP, DESCRIPTION_CAP, ATTENTION_CAP = 500, 80, 200, 300, 200


clean = prompts.clean


def _line(value: Any, limit: int) -> str:
    # Whitespace is collapsed as on screen, so that an answer can be matched against the dialog.
    return clean(" ".join(text.plain(value).split()), limit)


def _list(value: Any) -> list[Mapping[str, Any]]:
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


def _part(number: int, raw: Mapping[str, Any]) -> QuestionPart:
    labelled = [o for o in _list(raw.get("options")) if _line(o.get("label"), LABEL_CAP)]
    options = tuple(
        Option(
            n,
            _line(o.get("label"), LABEL_CAP),
            description=_line(o.get("description"), DESCRIPTION_CAP),
        )
        for n, o in enumerate(labelled[:MAX_OPTIONS], 1)
    )
    return QuestionPart(
        key=f"q{number}",
        text=_line(raw.get("question"), TEXT_CAP) or ASKS,
        title=_line(raw.get("header"), TITLE_CAP),
        options=options,
        multi=raw.get("multiSelect") is True,
        custom=True,
    )


def from_ask(tool_input: Any) -> Question | None:
    """The question of an AskUserQuestion call; None when it holds none."""
    raw = tool_input.get("questions") if isinstance(tool_input, Mapping) else None
    parts = tuple(_part(n, q) for n, q in enumerate(_list(raw)[:MAX_PARTS]))
    return Question(kind="claude", parts=parts) if parts else None


def attention(question: Question) -> str:
    """The first part and its option labels on one line."""
    first = question.parts[0]
    line = first.text + (" (choose several)" if first.multi else "")
    if first.options:
        line += " [" + " / ".join(o.label for o in first.options) + "]"
    return clean(line, ATTENTION_CAP)
