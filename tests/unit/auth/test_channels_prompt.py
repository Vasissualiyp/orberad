"""What a person is shown of a prompt: all of it, redacted, and the digest that names it."""

from __future__ import annotations

import dataclasses
import json
import tracemalloc

import pytest

from agentctl_core.agents.shown import digest, prompt
from agentctl_core.harness import prompts
from agentctl_core.harness.claude import hooks as claude
from agentctl_core.harness.codex import hooks as codex
from agentctl_core.harness.opencode import hooks as opencode
from agentctl_core.model import state
from agentctl_core.model.card import card_of, record_view
from agentctl_core.model.types import Agent, Option, Permission, Question, QuestionPart

SECRET = "ghp_" + "a1" * 18


def asked(module, tool: str, tool_input) -> Permission:
    payload = {"tool_name": tool, "tool_input": tool_input}
    return module.map_event("PermissionRequest", payload).fields["permission"]


@pytest.mark.parametrize("module", [claude, codex])
def test_a_long_command_is_whole_through_input(module) -> None:
    command = "echo " + "x" * 695
    permission = asked(module, "Bash", {"command": command})
    assert len(permission.text) == 500 and permission.whole
    assert permission.input == f"command: {command}"


@pytest.mark.parametrize("module", [claude, codex])
def test_a_command_too_long_for_input_is_not_whole(module) -> None:
    permission = asked(module, "Bash", {"command": "x" * 7000})
    assert not permission.whole and len(permission.input) == 6000


def test_a_command_that_text_shows_is_not_repeated() -> None:
    permission = asked(claude, "Bash", {"command": "ls -l", "description": "list"})
    assert permission.text == "Bash: ls -l"
    assert permission.input == "description: list" and permission.whole


def test_a_command_that_codex_folds_is_shown_as_it_is() -> None:
    permission = asked(codex, "Bash", {"command": "true\nfalse"})
    assert permission.text == "Bash: true false"
    assert permission.input == "command: true\nfalse" and permission.whole


def test_a_tool_shows_its_arguments_and_its_secrets_do_not() -> None:
    tool_input = {"title": "t", "body": f"token {SECRET}", "tags": ["a", 1]}
    permission = asked(claude, "mcp__tracker__open", tool_input)
    assert permission.text == "mcp__tracker__open"
    assert 'tags: ["a",1]' in permission.input and "title: t" in permission.input
    assert SECRET not in permission.input and not permission.whole


def test_a_value_like_the_shown_one_is_not_left_out() -> None:
    permission = asked(claude, "Write", {"file_path": "/a", "content": "/a"})
    assert permission.text == "Write: /a" and permission.input == "content: /a"


def test_control_characters_are_spelled_out() -> None:
    permission = asked(claude, "Bash", {"command": "ls \x1b[2K" + chr(0x202E)})
    assert "\\x1b" in permission.input and "\\u202e" in permission.input


@pytest.mark.parametrize("char", [0xD800, 0xA0, 0x3164, 0xFE01, 0xE0100, 0x200B, 0x0D, 0x9B])
def test_a_character_that_shows_nothing_is_spelled_out(char: int) -> None:
    permission = asked(claude, "Bash", {"command": f"ls {chr(char)}x"})
    assert f"command: ls {chr(char).encode('unicode_escape').decode()}x" == permission.input


def test_a_tool_whose_name_hides_something_is_not_whole() -> None:
    assert not asked(claude, "mcp__a" + chr(0x200B), {}).whole


def stored(permission: Permission, before: Agent | None = None) -> Permission:
    """As the record keeps it."""
    return state.merge(
        before or record(state="working", permission=None), {"permission": permission}
    ).permission


@pytest.mark.parametrize("module", [claude, codex])
@pytest.mark.parametrize("pad", ["", "x" * 600])
def test_a_command_that_redaction_hides_is_not_whole(module, pad: str) -> None:
    hidden = asked(module, "Bash", {"command": f'token="$(sh /tmp/x)" make {pad}'})
    kept = stored(hidden)
    assert "/tmp/x" not in kept.text + kept.input and not kept.whole
    assert stored(asked(module, "Bash", {"command": f"make {pad}"})).whole


def test_an_option_that_redaction_or_the_screen_hides_is_not_whole() -> None:
    fine = Permission("Bash: ls", (Option(1, "Yes"),), id="h1", whole=True)
    assert stored(fine).whole
    for label in (f"Yes, and allow {SECRET}", "Yes" + chr(0x200B)):
        assert not stored(dataclasses.replace(fine, options=(Option(1, label),))).whole


def test_a_second_request_while_one_waits_is_not_whole() -> None:
    """The screen may still show the first one."""
    waiting = record()
    again = dataclasses.replace(waiting.permission, options=())
    assert stored(again, waiting).whole
    assert not stored(dataclasses.replace(again, id="h2"), waiting).whole


class Counted(dict):
    """A tool input that counts how much of it is read."""

    read = 0

    def items(self):
        for pair in super().items():
            self.read += 1
            yield pair


@pytest.mark.parametrize("nested", [False, True])
def test_a_huge_input_is_read_up_to_the_cap_only(nested: bool) -> None:
    many = Counted((f"k{n}", "v") for n in range(100_000))
    found = prompts.approval("x", {"all": many} if nested else many, "x")
    assert many.read < 13_000 and not found["whole"] and len(found["input"]) == 6000


def test_a_huge_string_is_not_built_a_second_time() -> None:
    body = "x" * 20_000_000
    for given in ({"body": body}, {"body": {"deep": [body]}}):
        tracemalloc.start()
        try:
            found = prompts.approval("x", given, "x")
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        assert peak < 1_000_000 and not found["whole"]


def test_nested_values_are_compact_json() -> None:
    value = {"a": [1, None, True, 1.5, '"é\n', {}, []], "b": {"c": "d", "e": 2}}
    found = prompts.approval("x", {"v": value}, "x")
    assert found["input"] == "v: " + json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    deep: list = []
    for _ in range(10_000):
        deep = [deep]
    assert not prompts.approval("x", {"v": deep}, "x").get("whole")


def test_an_input_nobody_saw_is_not_whole() -> None:
    assert not asked(claude, "Bash", None).whole
    assert not Permission("Bash: ls").whole
    assert prompts.approval("x" * 201, {}, "x")["whole"] is False


def test_opencode_shows_what_its_request_holds() -> None:
    payload = {"id": "p1", "sessionID": "s", "action": "edit", "resources": ["a.py"]}
    patch = opencode.map_event("permission.asked", {**payload, "metadata": {"diff": "+x"}})
    permission = patch.fields["permission"]
    assert permission.text == "edit: a.py" and permission.whole
    assert permission.input == 'metadata: {"diff":"+x"}'
    many = opencode.map_event("permission.asked", {**payload, "resources": ["a b", "c"]})
    assert 'resources: ["a b","c"]' in many.fields["permission"].input
    short = opencode.map_event("permission.asked", {"id": "p1", "sessionID": "s"})
    assert not short.fields["permission"].whole


def record(**fields) -> Agent:
    permission = Permission(
        "Bash: ls", (Option(1, "Yes"), Option(2, "No")), id="h1", input="a: b", whole=True
    )
    base = {"state": "needs_permission", "state_since": "2026-01-01T00:00:00+00:00"}
    base |= {"key": "abc", "host": "box1", "kind": "fake", "permission": permission}
    return Agent(**base | fields)


def test_any_change_of_what_is_asked_changes_the_digest() -> None:
    rec = record()
    p = rec.permission
    changed = [
        dataclasses.replace(p, text="Bash: rm"),
        dataclasses.replace(p, input="a: c"),
        dataclasses.replace(p, id="h2"),
        dataclasses.replace(p, options=(Option(1, "Yes, always"), Option(2, "No"))),
        dataclasses.replace(p, whole=False),
    ]
    found = {digest(record(permission=one)) for one in changed}
    found.add(digest(record(state_since="2026-01-01T00:00:01+00:00")))
    found.add(digest(record(host="box2")))
    assert len(found) == 7 and digest(rec) not in found
    assert digest(rec) == digest(record())


def test_the_prompt_of_a_permission_and_of_a_question() -> None:
    shown = prompt(record())
    assert (shown.ref, shown.kind, shown.input, shown.whole) == (
        "box1/abc",
        "permission",
        "a: b",
        True,
    )
    assert shown.digest == digest(record())
    part = QuestionPart("q0", "Colour?", options=(Option(1, "Red"),))
    question = record(state="waiting_input", permission=None, question=Question("claude", (part,)))
    assert prompt(question).kind == "question" and prompt(question).parts == (part,)
    menu = record(state="waiting_input", permission=None, question=Question("screen", (part,)))
    assert prompt(menu).kind == "screen"  # shown, but never answered from a chat
    assert prompt(record(state="working", permission=None)) is None


def test_cards_and_pages_do_not_get_the_input() -> None:
    card = card_of(record()).permission
    assert (card.input, card.whole, card.text) == ("", False, "Bash: ls")
    assert record_view(record())["permission"]["input"] == ""
