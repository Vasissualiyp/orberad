import json
from dataclasses import dataclass

from agentctl_core.mcp import results
from agentctl_core.model.types import Card, Turn, TurnPage

SECRET = "sk-ant-" + "a" * 30


@dataclass(frozen=True)
class Item:
    ref: str = "box1/a"
    note: str = ""


def test_compact_drops_defaults_and_redacts() -> None:
    value = {
        "none": None,
        "rows": [{"a": None, "b": "", "c": [], "d": {}, "e": False, "f": 0, "g": {"h": None}}],
        "item": Item(),
        "key": f"use {SECRET} now",
        "long": "x" * 5000,
    }
    out = results.compact(value)
    assert out["none"] is None  # top-level keys stay
    assert out["rows"] == [{"e": False, "f": 0}]
    assert out["item"] == {"ref": "box1/a"}
    assert SECRET not in out["key"] and "redacted" in out["key"]
    assert len(out["long"]) == results.FIELD_MAX
    assert results.compact(results.Ready(long="x" * 5000))["long"] == "x" * 5000


def test_text_capped_with_truncated() -> None:
    assert results.text_of({"a": "ü"}) == '{"a":"ü"}'
    big = {"small": [1], "rows": ["x" * 1000] * 100}
    out = results.text_of(big)
    assert len(out) <= results.RESULT_MAX
    assert json.loads(out)["truncated"] is True and json.loads(out)["small"] == [1]
    assert 0 < len(json.loads(out)["rows"]) < 100
    assert len(results.text_of({"a": "x" * 100_000})) <= results.RESULT_MAX


def _page(*texts: str, **more: bool) -> TurnPage:
    turns = tuple(Turn(id=f"t{n}", role="user", text=t, ts=str(n)) for n, t in enumerate(texts))
    return TurnPage(turns, cursor="c", **more)


def test_turns_drop_oldest_first_and_note() -> None:
    out = results.turns(_page("a" * 600, "b" * 600, "c" * 300), 1000)
    assert [t["text"][0] for t in out["turns"]] == ["b", "c"]
    assert out["dropped_oldest"] == 1 and out["truncated"] is True
    assert out["note"] == results.DATA_NOTE
    whole = results.turns(_page("one", f"two {SECRET}"), 1000)
    assert whole["dropped_oldest"] == 0 and whole["truncated"] is False
    assert [t["ts"] for t in whole["turns"]] == ["0", "1"]
    assert SECRET not in json.dumps(whole)
    assert results.turns(_page("one", truncated_before=True), 1000)["truncated"] is True
    cut = results.turns(_page("z" * 3000), 1000)
    assert len(cut["turns"][0]["text"]) == 1000 and cut["truncated"] is True


def test_turns_never_outgrow_a_result() -> None:
    for page in (_page(*['"' * 8000] * 20), _page("\x01" * 60_000)):
        out = results.turns(page, results.CTX_MAX)
        assert out["turns"] and len(results.text_of(out)) <= results.RESULT_MAX
        assert len(json.loads(results.text_of(out))["turns"]) == len(out["turns"])


def test_row_shape() -> None:
    card = Card(
        ref="box1/a",
        host="box1",
        key="a",
        sid="abc123",
        kind="claude",
        state="idle",
        word="idle",
        state_since="2026-01-02T10:00:00+00:00",
        title="fix it",
        cwd="/srv/app",
        name="n",
        group_id="g-app",
        project_id="p-x",
    )
    assert results.row(card) == {
        "ref": "box1/a",
        "sid": "abc123",
        "name": "n",
        "kind": "claude",
        "state": "idle",
        "host": "box1",
        "cwd": "/srv/app",
        "task": "fix it",
        "group": "g-app",
        "project": "p-x",
        "since": "2026-01-02T10:00:00+00:00",
    }
