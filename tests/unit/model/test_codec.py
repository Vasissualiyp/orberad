"""model.codec: the JSON form of declared dataclasses."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Optional

import pytest

from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import (
    Agent,
    Answer,
    LayoutEntry,
    Mark,
    Option,
    PaneText,
    Question,
    QuestionPart,
    Registry,
    TmuxLoc,
    Usage,
)


def full_agent() -> Agent:
    part = QuestionPart(key="q0", text="Which?", options=(Option(1, "A"), Option(2, "B")))
    return Agent(
        key="fake-0123456789ab",
        host="box1",
        kind="fake",
        state="waiting_input",
        tmux=TmuxLoc(socket="/tmp/x.sock", window=2),
        question=Question(kind="fake", parts=(part,)),
        mark=Mark("done", "t1", "waiting_input", "t0"),
        tags=("a", "b"),
        refs={"demo": "7"},
        usage=Usage(working_s=1.5, turns=2),
        x={"demo": {"n": [1, 2]}},
    )


def test_nested_round_trip_through_json() -> None:
    agent = full_agent()
    data = json.loads(json.dumps(to_dict(agent)))
    assert data["question"]["parts"][0]["options"][1]["label"] == "B"
    assert data["tags"] == ["a", "b"]
    back = from_dict(Agent, data)
    assert back == agent
    assert isinstance(back.tags, tuple)
    assert isinstance(back.question.parts[0].options[0], Option)


def test_keys_follow_declaration_order() -> None:
    assert list(to_dict(Usage())) == ["working_s", "turns"]
    assert list(to_dict(full_agent()))[:3] == ["key", "host", "kind"]


def test_optional_nested_may_be_null_or_absent() -> None:
    data = {"key": "k", "host": "h", "kind": "fake", "tmux": None}
    agent = from_dict(Agent, data)
    assert agent.tmux is None
    assert agent.mark is None
    assert agent.state == "idle"
    assert agent.refs == {}


def test_dict_of_dataclasses() -> None:
    registry = Registry(rev=3, layout={"g-a": LayoutEntry(1.0, 2.0, r=3.0)})
    back = from_dict(Registry, to_dict(registry))
    assert back == registry
    assert isinstance(back.layout["g-a"], LayoutEntry)


def test_fixed_length_tuple() -> None:
    pane = PaneText(text="x", cursor=(3, 4))
    assert to_dict(pane)["cursor"] == [3, 4]
    assert from_dict(PaneText, to_dict(pane)) == pane
    with pytest.raises(ValueError, match=r"PaneText\.cursor: expected 2 items"):
        from_dict(PaneText, {"text": "x", "cursor": [1]})


def test_list_mapping_and_typing_optional() -> None:
    @dataclass
    class Holder:
        items: list[int]
        headers: Mapping[str, str] = field(default_factory=dict)
        old: Optional[str] = None  # noqa: UP045

    holder = from_dict(Holder, {"items": [1, 2], "headers": {"a": "b"}, "old": "c"})
    assert holder == Holder([1, 2], {"a": "b"}, "c")
    assert to_dict(holder) == {"items": [1, 2], "headers": {"a": "b"}, "old": "c"}


def test_unknown_keys_are_kept_on_a_record() -> None:
    data = {**to_dict(full_agent()), "future": {"a": 1}, "extra": "odd but kept"}
    agent = from_dict(Agent, data)
    assert agent.extra == {"future": {"a": 1}, "extra": "odd but kept"}
    out = to_dict(agent)
    assert out["future"] == {"a": 1}
    assert out["extra"] == "odd but kept"
    assert from_dict(Agent, out) == agent


def test_extra_never_clobbers_a_declared_field() -> None:
    agent = Agent(key="k", host="box1", kind="fake", extra={"state": "dead", "new": 1})
    out = to_dict(agent)
    assert out["state"] == "idle"
    assert out["new"] == 1


def test_unknown_keys_are_dropped_without_a_flatten_field() -> None:
    usage = from_dict(Usage, {"turns": 1, "other": 2})
    assert usage == Usage(turns=1)
    assert "other" not in to_dict(usage)


def test_int_is_accepted_for_float() -> None:
    usage = from_dict(Usage, {"working_s": 3})
    assert usage.working_s == 3.0
    assert type(usage.working_s) is float


def test_any_values_pass_through() -> None:
    answer = from_dict(Answer, {"parts": [{"key": "q0", "values": [None, True, 1]}]})
    assert answer.parts == ({"key": "q0", "values": [None, True, 1]},)


def test_output_does_not_share_containers_with_the_object() -> None:
    agent = full_agent()
    out = to_dict(agent)
    out["x"]["demo"]["n"].append(3)
    out["refs"]["demo"] = "8"
    assert agent.x == {"demo": {"n": [1, 2]}}
    assert agent.refs == {"demo": "7"}


BASE: dict[str, Any] = {"key": "k", "host": "box1", "kind": "fake"}


@pytest.mark.parametrize(
    ("cls", "data", "message"),
    [
        (Agent, {"key": "k", "host": "box1"}, "Agent.kind: missing"),
        (Agent, {**BASE, "state": None}, "Agent.state: must not be null"),
        (Agent, {**BASE, "tags": None}, "Agent.tags: must not be null"),
        (Agent, {**BASE, "rev": True}, "Agent.rev: expected an integer"),
        (Agent, {**BASE, "rev": 1.5}, "Agent.rev: expected an integer"),
        (Agent, {**BASE, "rev": "1"}, "Agent.rev: expected an integer"),
        (Usage, {"working_s": False}, "Usage.working_s: expected a number"),
        (Usage, {"working_s": 10**400}, "Usage.working_s: number too large"),
        (Agent, {**BASE, "pinned": 1}, "Agent.pinned: expected a boolean"),
        (Agent, {**BASE, "cwd": 5}, "Agent.cwd: expected a string"),
        (Agent, {**BASE, "name": 5}, "Agent.name: expected a string"),
        (Agent, {**BASE, "tags": "ab"}, "Agent.tags: expected a list"),
        (Agent, {**BASE, "tags": ["a", 2]}, "Agent.tags[1]: expected a string"),
        (Agent, {**BASE, "refs": []}, "Agent.refs: expected an object"),
        (Agent, {**BASE, "refs": {"a": 1}}, "Agent.refs.a: expected a string"),
        (Agent, {**BASE, "x": {1: 2}}, "Agent.x: keys must be strings"),
        (Agent, {**BASE, "tmux": "no"}, "Agent.tmux: expected an object"),
        (Agent, {**BASE, "tmux": {}}, "Agent.tmux.socket: missing"),
        (
            Agent,
            {**BASE, "question": {"kind": "fake", "parts": [{"key": "q0"}]}},
            "Agent.question.parts[0].text: missing",
        ),
        (Usage, [], "Usage: expected an object"),
    ],
)
def test_bad_data_names_the_field(cls: type, data: Any, message: str) -> None:
    with pytest.raises(ValueError) as caught:
        from_dict(cls, data)
    assert str(caught.value) == message


@pytest.mark.parametrize("hint", [int | str, set[str], dict[int, str]])
def test_unsupported_declarations_are_a_programming_error(hint: Any) -> None:
    Odd = dataclass(type("Odd", (), {"__annotations__": {"v": hint}}))
    with pytest.raises(TypeError, match=r"Odd\.v: unsupported type"):
        from_dict(Odd, {"v": {}})
