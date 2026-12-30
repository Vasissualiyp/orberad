from __future__ import annotations

from typing import Any

import pytest

from agentctl_core.groups import args
from agentctl_core.kernel.errors import Refused


def refused(function: Any, *values: Any) -> str:
    with pytest.raises(Refused) as caught:
        function(*values)
    assert caught.value.code == "bad_request"
    return caught.value.text


def test_take_refuses_unknown_and_missing() -> None:
    args.take({"a": 1, "c": 2}, "op", "a", "b c")
    assert refused(args.take, {}, "op", "b a") == "op needs a, b"
    assert refused(args.take, {"a": 1, "z": 1, 7: 1}, "op", "a") == "op does not take 7, z"


def test_name_of_collapses_whitespace_and_limits() -> None:
    assert args.name_of("  two \n\t words ", "a name") == "two words"
    assert args.name_of("x" * 60, "a name") == "x" * 60
    for value in ("", "  \n", "x" * 61, None, 5):
        assert refused(args.name_of, value, "a name").startswith("a name must be")


def test_colour_and_description_bounds() -> None:
    assert [args.colour_of(0), args.colour_of(255)] == [0, 255]
    for value in (-1, 256, True, 1.0, "1", None):
        refused(args.colour_of, value)
    assert [args.description_of(None), args.description_of("d" * 500)] == ["", "d" * 500]
    for value in ("d" * 501, 3, ["d"]):
        refused(args.description_of, value)


def test_id_list_limit() -> None:
    assert args.id_list(("b", "a", "b"), "ids", 3) == ["b", "a"]
    for value in ([], ["a", "b", "c", "d"], "abc", [""], [1], None):
        refused(args.id_list, value, "ids", 3)


def test_flag_takes_only_booleans() -> None:
    assert args.flag({}, "x", True) is True and args.flag({"x": False}, "x", True) is False
    refused(args.flag, {"x": 1}, "x")


def test_keywords_are_trimmed_and_bounded() -> None:
    assert args.keywords_of([" a ", "a", "b"], 3) == ("a", "b")
    for value in (["a"] * 4, ["x" * 41], [" "], [1], "a"):
        refused(args.keywords_of, value, 3)


def test_rule_of_stores_one_form() -> None:
    rule = args.rule_of({"type": "cwd_prefix", "value": " ~/src/app/ "})
    assert rule == {"type": "cwd_prefix", "host": "*", "value": "~/src/app"}
    assert args.rule_of({"type": "git_common", "value": "//"})["value"] == "/"
    plugin = args.rule_of({"type": "ci", "value": "a/", "host": "box1"}, ("ci",))
    assert plugin == {"type": "ci", "host": "box1", "value": "a/"}
    assert args.same_rule(rule, {**rule, "host": "*"}) and not args.same_rule(rule, plugin)
    for value in (
        None,
        {"type": "cwd_prefix"},
        {"type": ["cwd_prefix"], "value": "/a"},
        {"type": "ci", "value": "a"},
        {"type": "project", "value": "  "},
        {"type": "project", "value": "v" * 401},
        {"type": "project", "value": "a", "host": "h" * 81},
        {"type": "project", "value": "a", "extra": 1},
    ):
        refused(args.rule_of, value)
