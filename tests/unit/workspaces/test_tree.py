"""The shape of a saved workspace."""

from __future__ import annotations

import json

import pytest

from agentctl_core.kernel.errors import Refused
from agentctl_core.workspaces import tree


def panel(number: int = 1, kind: str = "list", state: dict | None = None, **more) -> dict:
    ident = f"p-panel{number:03}"
    return {"type": "panel", "id": ident, "panel": kind, "state": state or {}, **more}


def split(a: dict, b: dict, ratio: float = 0.5, way: str = "h") -> dict:
    return {"type": "split", "dir": way, "ratio": ratio, "a": a, "b": b}


def chain(count: int) -> dict:
    found = panel(0)
    for number in range(1, count):
        found = split(found, panel(number))
    return found


def reason(root: object, checks: dict | None = None) -> str:
    with pytest.raises(Refused) as caught:
        tree.check(root, checks)
    assert caught.value.code == "bad_request"
    return caught.value.text


@pytest.mark.parametrize(
    ("root", "words"),
    [
        ([], "not a node"),
        (None, "not a node"),
        ({"type": "tabs"}, "not a node"),
        (split(panel(), {}), "not a node"),
        ({**split(panel(1), panel(2)), "dir": "x"}, "bad split"),
        ({**split(panel(1), panel(2)), "ratio": "0.5"}, "bad split"),
        ({**split(panel(1), panel(2)), "ratio": True}, "bad split"),
        ({**split(panel(1), panel(2)), "ratio": float("nan")}, "bad split"),
        ({"type": "split", "dir": "h", "ratio": 0.5, "a": panel()}, "bad split"),
        ({**panel(), "id": "p-AB"}, "bad panel"),
        ({**panel(), "panel": "9x"}, "bad panel"),
        ({**panel(), "state": []}, "bad panel"),
        ({"type": "panel", "id": "p-contract", "panel": "list"}, "bad panel"),
        (panel(state={"n": float("inf")}), "panel p-panel001: Out of range float"),
        (split(panel(1), panel(1)), "duplicate panel id"),
        (panel(state={"text": "x" * tree.LIMITS["state_bytes"]}), "state too large"),
    ],
)
def test_every_reason(root: object, words: str) -> None:
    assert reason(root).startswith(words)


def test_depth_and_panel_count() -> None:
    assert tree.check(chain(9))["type"] == "split"  # depth 8
    assert reason(chain(10)) == "too deep"

    def level(numbers: range) -> dict:
        half = len(numbers) // 2
        if not half:
            return panel(numbers[0])
        return split(level(numbers[:half]), level(numbers[half:]))

    tree.check(level(range(12)))
    assert reason(level(range(13))) == "too many panels"


def test_ratios_are_rounded_and_clamped_and_unknown_keys_dropped() -> None:
    root = split(split(panel(1), panel(2), 0.999), panel(3), 0.123456)
    root["junk"] = 1
    root["x"] = {"kept": True}
    found = tree.check(root)
    assert found["ratio"] == 0.1235 and found["a"]["ratio"] == 0.95
    assert "junk" not in found and found["x"] == {"kept": True}
    assert tree.check(split(panel(1), panel(2), -3))["ratio"] == 0.05


def test_only_the_first_follow_chat_stays() -> None:
    follow = {"mode": "follow", "ref": None}
    chats = [panel(n, "chat", dict(follow)) for n in (1, 2, 3)]
    found = tree.check(split(split(chats[0], chats[1]), chats[2]))
    states = [found["a"]["a"]["state"], found["a"]["b"]["state"], found["b"]["state"]]
    assert states == [follow, {"ref": None}, {"ref": None}]


def test_a_check_replaces_the_state_or_names_the_panel() -> None:
    def chat(state: dict) -> dict:
        if state.get("ref") == 7:
            raise ValueError("ref must be a text")
        return {"ref": state.get("ref")}

    checks = {"chat": chat}
    assert tree.check(panel(1, "chat", {"other": 1}), checks)["state"] == {"ref": None}
    assert reason(panel(1, "chat", {"ref": 7}), checks) == "panel p-panel001: ref must be a text"


def test_an_unknown_type_is_kept_byte_for_byte_and_empty_stays_empty() -> None:
    state = {"b": 1.5, "a": ["é", None, {"z": 0}]}
    found = tree.check(panel(1, "x.sample", state), {"chat": dict})
    assert json.dumps(found["state"]) == json.dumps(state)
    assert tree.check({}) == {} and tree.normalise({}) == {}


def test_size_and_count() -> None:
    assert tree.size("n", {}) == len('{"name":"n","root":{}}')
    assert tree.count(chain(3)) == 3 and tree.count({}) == 0 and tree.count("junk") == 0
