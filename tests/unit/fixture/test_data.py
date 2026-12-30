"""The inventory of the generated world, and its determinism."""

from __future__ import annotations

from typing import Any

from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import MARKERS, WORDS, Card, Fleet, TurnPage
from agentctl_core.web.fixture import FixtureBackend
from agentctl_core.web.fixture.data import HOSTILE, KEYS


def backend(seed: int = 0) -> FixtureBackend:
    return FixtureBackend(seed)


def cards(b: FixtureBackend, *, all: bool = True) -> dict[str, Card]:
    return {c.key: c for c in b.fleet(all=all).cards}


def turns(b: FixtureBackend, key: str) -> Any:
    return b.transcript(key, limit=200).turns


def test_every_state_and_word_is_present() -> None:
    found = cards(backend())
    assert {c.word for c in found.values()} == set(WORDS)
    assert {c.kind for c in found.values()} == {"claude", "codex", "opencode", "fake"}
    assert 14 <= len(found) <= 20


def test_named_features() -> None:
    found = cards(backend())
    at = {purpose: found[key] for purpose, key in KEYS.items()}
    assert len(at["permission"].permission.options) == 3 and at["permission"].pinned
    assert at["permission"].permission.expect_since == at["permission"].state_since
    assert len(at["question"].question.parts) == 1 and not at["question"].question.parts[0].multi
    assert at["multiselect"].question.parts[0].multi
    assert len(at["form"].question.parts) > 1
    assert at["limit"].limit.reset_at > 1_900_000_000
    assert at["error"].state == "error" and at["error"].attention
    assert at["background"].word == "background" and at["background"].background
    assert at["dead"].word == "dead"
    assert at["unseen"].unseen
    assert at["marked"].mark == "done"
    for name in ("subagent", "subagent2"):
        assert at[name].sub and at[name].parent == at["parent"].ref
    assert at["handoff"].handoff_to[0]["ref"] == at["unseen"].ref
    assert at["unseen"].handoff_from["ref"] == at["handoff"].ref
    assert at["stale"].host_stale
    assert at["plugin"].x["sample"]["tickets"] == 3
    assert at["plugin"].x["fixture"] == {"tests": 12, "failing": 0}
    assert at["parent"].project_id == "p-demo-project" and at["parent"].group_id


def test_subagents_are_left_out_unless_all() -> None:
    fleet = backend().fleet()
    assert fleet.hidden_count == 2
    assert not [c for c in fleet.cards if c.sub]


def test_hosts_groups_and_projects() -> None:
    fleet = backend().fleet()
    hosts = {h.name: h for h in fleet.hosts}
    assert hosts["box1"].local and hosts["box1"].up and hosts["box2"].up
    assert hosts["box3"].stale and not hosts["box3"].up and hosts["box3"].error
    assert [g.id for g in fleet.groups] == ["g-demo-project", "g-docs"]
    assert all(g.counts and g.colour_hex.startswith("#") for g in fleet.groups)
    assert len(fleet.projects) == 2 and any(p.master for p in fleet.projects)
    assert set(fleet.layout) == {"g-demo-project", "g-docs"}
    assert from_dict(Fleet, to_dict(fleet)) == fleet


def test_every_marker_and_kind_of_tool_row() -> None:
    b = backend()
    every = [t for key in cards(b) for t in turns(b, key)]
    assert {t.marker for t in every if t.marker} == set(MARKERS)
    tools = [tool for t in every for tool in t.tools]
    assert {t.kind for t in tools} >= {"bash", "edit", "read", "search", "web", "agent", "mcp"}
    assert any(t.diff for t in tools) and any(t.subagent for t in tools)
    assert any(t.output is None for t in tools)
    assert any(t.output and t.output.is_error for t in tools)
    assert any(t.thinking for t in every)
    assert any(t.text_truncated and len(t.text) == 8000 for t in every)
    assert all(len(t.text) <= 8000 for t in every)


def test_the_long_conversation_pages_without_gaps() -> None:
    b = backend()
    page = b.transcript(KEYS["long"])
    assert len(page.turns) == 40 and page.truncated_before
    seen = [t.id for t in page.turns]
    while page.truncated_before:
        page = b.transcript(KEYS["long"], before=page.first)
        seen = [t.id for t in page.turns] + seen
    assert len(seen) == len(set(seen)) == 300 and seen == sorted(seen)


def test_around_and_a_bad_before() -> None:
    b = backend()
    page = b.transcript(KEYS["long"], around="t0100", limit=10)
    assert "t0100" in [t.id for t in page.turns] and len(page.turns) == 10
    # what follows the page is asked for from its cursor, like the rest of a since= chain
    assert page.more and page.truncated_before
    seen = [t.id for t in page.turns]
    while page.more:
        page = b.transcript(KEYS["long"], since=page.cursor, limit=40)
        seen += [t.id for t in page.turns if t.id not in seen]
    newest = [t.id for t in b.transcript(KEYS["long"], limit=1).turns]
    start = int(seen[0][1:])
    assert seen[-1] == newest[-1] and seen == [f"t{n:04d}" for n in range(start, start + len(seen))]
    assert not b.transcript(KEYS["long"], around=newest[-1], limit=10).more
    assert b.transcript(KEYS["long"], before="nonsense").reset


def test_the_hostile_agent() -> None:
    b = backend()
    text = "".join(t.text for t in turns(b, KEYS["hostile"]))
    for hostile in HOSTILE:
        assert hostile in text
    assert any(len(line) >= 20_000 for line in b.screen(KEYS["hostile"]).text.splitlines())
    assert "\x1b" not in b.screen(KEYS["marked"], ansi=False).text
    assert "<script>" in cards(b)[KEYS["hostile"]].title
    full = b.tool_output(KEYS["hostile"], "tool-3")
    assert full.bytes > 20_000


def test_permission_turn_carries_the_state_it_answers() -> None:
    b = backend()
    card = cards(b)[KEYS["permission"]]
    marked = [t for t in turns(b, card.key) if t.marker == "permission_pending"]
    assert marked[0].expect_since == card.state_since and len(marked[0].options) == 3


def _everything(b: FixtureBackend) -> Any:
    keys = sorted(cards(b))
    pages = [to_dict(b.transcript(k, limit=200)) for k in keys]
    return [to_dict(b.fleet(all=True)), pages, to_dict(b.timeline(None, "", "", None, 1000))]


def test_the_same_seed_and_steps_give_the_same_world() -> None:
    one, two = backend(3), backend(3)
    for b in (one, two):
        b.step(10)
        b.step(60, 3)
    assert _everything(one) == _everything(two)


_VARYING = {
    "text",
    "title",
    "task",
    "last_prompt",
    "last_output",
    "summary",
    "attention",
    "thinking",
    "ts",
    "state_since",
    "started_at",
    "last_event_at",
    "updated_at",
    "note",
    "expect_since",
    "html",
    "head",
    "tail",
    "bytes",
    "lines",
    "cursor",
    "epoch",
    "end",
    "name",
}


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in value.items() if k not in _VARYING}
    return [_shape(v) for v in value] if isinstance(value, list) else value


def test_other_seeds_differ_in_texts_and_times_only() -> None:
    one, two = backend(0), backend(1)
    assert _everything(one) != _everything(two)
    assert [c.key for c in one.fleet(all=True).cards] == [c.key for c in two.fleet(all=True).cards]
    assert _shape(to_dict(one.fleet(all=True))) == _shape(to_dict(two.fleet(all=True)))


def test_seed_minus_one_is_an_empty_fleet() -> None:
    b = backend(-1)
    fleet = b.fleet(all=True)
    assert fleet.cards == () and fleet.groups == () and len(fleet.hosts) == 3
    assert b.step(100) == [] and b.timeline(None, "", "", None, 10).events == ()
    assert b.workspaces() == ()


def test_a_page_round_trips() -> None:
    page = backend().transcript(KEYS["stream"])
    assert from_dict(TurnPage, to_dict(page)) == page
