from __future__ import annotations

import pytest

from agentctl_core.harness.claude import HARNESS, questions


def test_parts_and_attention() -> None:
    question = questions.from_ask(
        {
            "questions": [
                {
                    "question": "Which\n  fruits?",
                    "header": "Fruits",
                    "multiSelect": True,
                    "options": [{"label": " Apple  pie "}, {"label": ""}, "x", {"label": "Plum"}],
                }
            ]
        }
    )
    [part] = question.parts
    assert question.kind == "claude"
    assert (part.text, part.title, part.multi, part.custom) == (
        "Which fruits?",
        "Fruits",
        True,
        True,
    )
    assert [(o.n, o.label) for o in part.options] == [(1, "Apple pie"), (2, "Plum")]
    assert questions.attention(question) == "Which fruits? (choose several) [Apple pie / Plum]"


def test_a_part_without_text_or_options() -> None:
    question = questions.from_ask({"questions": [{}]})
    assert questions.attention(question) == questions.ASKS


@pytest.mark.parametrize("value", [None, "x", {}, {"questions": "no"}, {"questions": [None, 3]}])
def test_nothing_asked(value: object) -> None:
    assert questions.from_ask(value) is None


def test_caps() -> None:
    assert HARNESS.caps == {
        "hooks", "submit", "resume", "questions", "answer", "scrape", "transcript", "subagents",
        "around", "tool_output", "models", "read_only",
    }  # fmt: skip
