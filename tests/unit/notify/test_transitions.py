"""Which changes raise a note, and what the note says."""

from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest

from agentctl_core.kernel.clock import iso
from agentctl_core.model.types import Card, Permission, Question, QuestionPart
from agentctl_core.notify import kinds, transitions

NOW = 1_900_000_000.0
SECRET = "sk-" + "a1B2" * 8


def card(word: str = "working", age: float = 5.0, **over) -> Card:
    fields = dict(
        ref="box1/c-1",
        host="box1",
        key="c-1",
        sid="c1",
        kind="claude",
        state=word,
        word=word,
        state_since=iso(NOW - age),
        cwd="/home/alice/src/web/api",
        name="alice-api",
    )
    return Card(**{**fields, **over})


def before(*cards: Card) -> dict[str, Card]:
    return {c.ref: c for c in cards}


def notes(old: Card | None, new: Card) -> list[dict]:
    return transitions.notes_from(before(old) if old else {}, [new], NOW)


@pytest.mark.parametrize(
    ("word", "kind", "phrase"),
    [
        ("needs_permission", "permission", "needs permission"),
        ("waiting_input", "question", "asked a question"),
        ("error", "error", "hit an error"),
        ("done", "done", "finished"),
        ("limited", "limited", "hit a usage limit"),
    ],
)
def test_each_raising_word(word: str, kind: str, phrase: str) -> None:
    (note,) = notes(card(), card(word))
    assert note["kind"] == kind and note["title"] == f"alice-api {phrase}"


@pytest.mark.parametrize("word", ["working", "idle", "background", "dead"])
def test_other_words_are_silent(word: str) -> None:
    assert notes(card("needs_permission"), card(word)) == []


def test_done_after_a_handoff() -> None:
    (note,) = notes(card(), card("done", handoff_from={"ref": "box1/c-0"}))
    assert note["kind"] == "handoff" and note["title"].endswith("handoff finished")


def test_the_fields() -> None:
    new = card("waiting_input", ref="box1/a b", name=None)
    (note,) = notes(card(ref="box1/a b"), new)
    assert note["id"].startswith("n-") and len(note["id"]) == 14
    assert note["title"] == "c1 asked a question"
    assert note["ref"] == "box1/a b" and note["url"] == "/app/agents/box1/a%20b"
    assert note["tag"] == "a-" + hashlib.sha256(b"box1/a b").hexdigest()[:16]
    assert note["since"] == new.state_since and note["ts"] == iso(NOW)
    assert note["place"] == note["text"] == "web/api"
    assert note["count"] == 1 and "detail" not in note
    (bare,) = notes(card(), card("error", cwd="", place="repo"))
    assert bare["place"] == "repo"


def test_entering_again_needs_a_newer_state() -> None:
    old = card("waiting_input", age=100)
    assert notes(old, old) == []
    assert len(notes(old, card("waiting_input", age=5))) == 1


def test_the_first_snapshot_raises_nothing() -> None:
    assert transitions.notes_from(None, [card("error")], NOW) == []


@pytest.mark.parametrize(
    "over",
    [
        {"sub": True},
        {"parent": "box1/c-0"},
        {"main": False},
        {"host_stale": True},
        {"mark": "done"},
        {"state_since": iso(NOW - 601)},
        {"state_since": ""},
    ],
)
def test_silent_cards(over: dict) -> None:
    assert notes(card(), replace(card("done"), **over)) == []


def test_a_new_card_must_be_fresh() -> None:
    assert len(notes(None, card("error", age=59))) == 1
    assert notes(None, card("error", age=61)) == []


def test_detail_is_redacted_and_cut() -> None:
    prompt = Permission(f"run\n  curl -H token={SECRET} " + "x" * 200)
    (note,) = notes(card(), card("needs_permission", permission=prompt))
    assert SECRET not in note["detail"] and "redacted" in note["detail"]
    assert len(note["detail"]) <= 100 and "\n" not in note["detail"]
    question = Question("fake", (QuestionPart("q0", f"Use {SECRET}?"),))
    (asked,) = notes(card(), card("waiting_input", question=question))
    assert asked["detail"].startswith("Use ‹redacted:")


def test_needs_you_counts_waiting_main_agents() -> None:
    cards = [
        card("needs_permission"),
        card("waiting_input"),
        card("error"),
        card("waiting_input", sub=True),
        card("waiting_input", host_stale=True),
    ]
    assert transitions.needs_you(cards) == 2


def test_a_device_note() -> None:
    data = {"id": "d9", "name": "n" * 60, "role": "viewer", "method": "link"}
    note = transitions.device_note(data, NOW)
    assert note["kind"] == "device" and note["title"] == "New device paired"
    assert note["url"] == "/app/settings" and note["tag"] == "device" and note["exclude"] == "d9"
    name = note["text"].removesuffix(" (viewer, link)")
    assert name.startswith("nnn") and len(name) <= 40


def test_a_requested_note() -> None:
    data = {"kind": "sample-c.ping", "title": f"token={SECRET}", "ref": "box1/c-1"}
    note = transitions.request_note({**data, "url": "https://example.com/"}, NOW)
    assert SECRET not in note["title"] and note["url"] == "/app/agents/box1/c-1"
    plain = transitions.request_note({"kind": "x", "title": "t", "url": "/app/settings"}, NOW)
    assert plain["url"] == "/app/settings" and "ref" not in plain
    assert "ref" not in transitions.request_note({"kind": "x", "title": "t", "ref": "junk"}, NOW)
    for bad in ({"title": "t"}, {"kind": "x"}, {"kind": 3, "title": "t"}):
        with pytest.raises(ValueError):
            transitions.request_note(bad, NOW)


def test_the_kind_table() -> None:
    table = {k.id: k.default for k in kinds.KINDS}
    assert [k for k, on in table.items() if not on] == ["limited"]
    assert set(table) == set(kinds.DELIVERY)
    assert kinds.delivery("sample-c.ping") == (3600, "normal")
    assert kinds.actions("question") == ["open", "reply"]
    assert kinds.actions("done") == ["open", "seen", "mute"]
    assert kinds.actions("permission") == ["open"]
