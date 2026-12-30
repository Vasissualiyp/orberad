from __future__ import annotations

import pytest

from orberad.model import card, ids
from orberad.model.codec import from_dict, to_dict
from orberad.model.types import (
    Agent,
    Card,
    Limit,
    Mark,
    Option,
    Permission,
    Question,
)

SINCE = "2030-01-01T12:00:00+00:00"
LATER = "2030-01-01T13:00:00+00:00"


def agent(**fields) -> Agent:
    base = {"key": "fake-1", "host": "box1", "kind": "fake", "state_since": SINCE}
    return Agent(**{**base, **fields})


def test_card_of_a_full_record(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", "/home/alice")
    rec = agent(
        state="needs_permission",
        attention="may\nI " + "a" * 300,
        permission=Permission("may I", (Option(1, "Yes"),), expect_since="old"),
        question=Question("fake", ()),
        limit=Limit("l"),
        cwd="/home/alice/demo-project",
        branch="main",
        model="m",
        name="n",
        label="a  label " + "l" * 200,
        task="task",
        parent="fake-0",
        pinned=True,
        origin="web",
        refs={"ns": "1"},
        background="1 shell",
        started_at=SINCE,
        last_event_at=LATER,
        spawned_by="box1/fake-9",
        x={"one": 1},
    )
    got = card.card_of(rec, host_stale=True, extra_x={"two": 2})
    assert got.ref == "box1/fake-1"
    assert got.sid == ids.sid("box1", "fake-1")
    assert got.word == "needs_permission"
    assert got.title.startswith("a label lll") and len(got.title) == 120
    assert got.attention.startswith("may I a") and len(got.attention) == 160
    assert got.permission.expect_since == SINCE
    assert (got.place, got.cwd, got.branch) == ("demo-project", rec.cwd, "main")
    assert (got.main, got.sub, got.parent) == (False, True, "box1/fake-0")
    assert (got.pinned, got.host_stale, got.origin, got.refs) == (True, True, "web", {"ns": "1"})
    assert (got.question, got.limit, got.background) == (rec.question, rec.limit, "1 shell")
    assert (got.model, got.name, got.spawned_by) == ("m", "n", "box1/fake-9")
    assert got.x == {"one": 1, "two": 2} and rec.x == {"one": 1}
    assert from_dict(Card, to_dict(got)) == got


def test_title_falls_back_to_summary_then_task() -> None:
    assert card.card_of(agent(summary="s", task="t")).title == "s"
    assert card.card_of(agent(task="t")).title == "t"
    assert card.card_of(agent()).main


@pytest.mark.parametrize(
    ("fields", "unseen", "mark"),
    [
        ({"state": "done"}, True, None),
        ({"state": "done", "seen_at": "2000-01-01T00:00:00+00:00"}, True, None),
        ({"state": "done", "seen_at": LATER}, False, None),
        ({"state": "idle"}, False, None),
        ({"state": "done", "mark": Mark("working", SINCE, "done", SINCE)}, False, "working"),
        ({"state": "done", "mark": Mark("working", SINCE, "done", "x")}, True, None),
    ],
)
def test_unseen_and_mark(fields: dict, unseen: bool, mark: str | None) -> None:
    got = card.card_of(agent(**fields))
    assert (got.unseen, got.mark) == (unseen, mark)


@pytest.mark.parametrize(
    ("cwd", "shown"),
    [
        ("", ""),
        ("/", "/"),
        ("/srv/data/", "data"),
        ("/home/alice", "~"),
        ("/home/alice/src/demo", "demo"),
        ("/home/bob", "~"),
        ("/Users/bob", "~"),
        ("/home/alice/src/demo/worktrees/fix", "demo/wt:fix"),
        ("/home/alice/src/demo/.worktrees/fix/sub/dir", "demo/wt:fix"),
        ("/home/alice/src/worktrees", "worktrees"),
        ("/worktrees/x", "x"),
    ],
)
def test_place(cwd: str, shown: str) -> None:
    assert card.place(cwd, home="/home/alice") == shown


def test_home_is_matched_by_whole_components() -> None:
    assert card.place("/srv/al", home="/srv/al") == "~"
    assert card.place("/srv/alpha", home="/srv/al") == "alpha"


def test_rank_orders_cards() -> None:
    cards = [card.card_of(agent(key=f"fake-{s}", state=s)) for s in ("dead", "working", "error")]
    assert [c.state for c in card.rank(cards)] == ["error", "working", "dead"]


@pytest.mark.parametrize(
    ("task", "title"),
    [
        ("Fix the login page", "Fix the login page"),
        # the first sentence, when there is one
        ("Fix the login page. Then run the tests and tell me.", "Fix the login page"),
        ("Why does it fail? Look at the logs", "Why does it fail?"),
        # cut at a word near 48 characters
        (
            "Rewrite the parser so that it reads nested tables and arrays of tables",
            "Rewrite the parser so that it reads nested…",
        ),
        # no reference tokens in front, no markdown marks
        ("@agent:box1/ab12 @group:docs review **this** change", "review this change"),
        ("## Plan: `make check` green", "Plan: make check green"),
        ("- [the guide](https://example.com/g) needs a table", "the guide needs a table"),
        # a bare path says little: what follows it does, else its last part
        ("/srv/app/src/parser.py: the indent is wrong", "the indent is wrong"),
        ("~/src/app/parser.py", "parser.py"),
        # an abbreviation or a version is not the end of a sentence
        ("Use v1.2 of the API. Then stop", "Use v1.2 of the API"),
        ("", ""),
        ("@agent:box1/ab12", "@agent:box1/ab12"),
        # what another agent sent: its text, not the line that says who sent it
        (
            "[orberad-message from=box1/c-0a1b hop=1/3]\nCheck the parser. Then go",
            "Check the parser",
        ),
        ("[orberad-message from=unknown hop=2/3]\nHello there", "Hello there"),
        # only at the very start
        (
            "Read [orberad-message from=box1/x hop=1/3]",
            "Read [orberad-message from=box1/x hop=1/3]",
        ),
    ],
)
def test_a_title_from_the_first_prompt_is_short(task: str, title: str) -> None:
    assert card.short_title(task) == title
    assert len(card.short_title(task)) <= 49


def test_only_a_title_from_the_first_prompt_is_shortened() -> None:
    long = "Rewrite the parser so that it reads nested tables and arrays of tables"
    assert card.card_of(agent(task=long)).title == card.short_title(long)
    assert card.card_of(agent(task=long)).task == long
    assert card.card_of(agent(task="t", summary=long)).title == long
    assert card.card_of(agent(task="t", label=long)).title == long
