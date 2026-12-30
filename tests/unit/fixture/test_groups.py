"""What the fixture's group operations do beyond the backend contract."""

from __future__ import annotations

import pytest

from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.web.fixture.backend import FixtureBackend
from agentctl_core.web.fixture.data import KEYS

PERSON = Actor("web", human=True, via="click")
DEMO, DOCS = "g-demo-project", "g-docs"
STREAM, QUESTION = f"box1/{KEYS['stream']}", f"box1/{KEYS['question']}"
PARENT = f"box1/{KEYS['parent']}"


@pytest.fixture
def b() -> FixtureBackend:
    return FixtureBackend()


def op(b: FixtureBackend, name: str, /, **args: object):
    return b.group_op(name, args, PERSON, None)


def project(b: FixtureBackend, pid: str):
    return next(p for p in b.groups().projects if p.id == pid)


def test_the_world_has_something_to_edit(b: FixtureBackend) -> None:
    registry = b.groups()
    assert all(g.rules and g.keywords and g.description for g in registry.groups)
    assert project(b, "p-demo-project").master == PARENT


def test_revisions_move_only_for_what_changed(b: FixtureBackend) -> None:
    seen: list = []
    b.subscribe(seen.append)
    before = b.fleet()
    op(b, "project", action="collapse", project="p-docs")
    folded = b.fleet()
    assert folded.projects_rev == before.projects_rev + 1 and folded.rev > before.rev
    assert folded.groups == before.groups and folded.layout_rev == before.layout_rev
    assert [e.name for e in seen] == ["group.changed"]
    op(b, "project", action="collapse", project="p-docs")  # nothing to do
    op(b, "rename", group=DOCS, new_name="docs")
    assert b.fleet().projects_rev == folded.projects_rev and len(seen) == 1


def test_a_refused_operation_leaves_no_half_of_itself(b: FixtureBackend) -> None:
    before = b.groups()
    with pytest.raises(NotFound):
        op(b, "reorder", ids=[DOCS, "g-none"])
    with pytest.raises(NotFound):
        op(b, "set", ids=[STREAM, "nobody"], group=DOCS)
    with pytest.raises(Refused):
        op(b, "layout", layouts={DOCS: {"x": 9, "y": 9}, DEMO: {"x": "no", "y": 0}})
    assert b.groups() == before


def test_remember_makes_a_rule_once(b: FixtureBackend) -> None:
    gid = op(b, "new", name="Kept").groups[-1].id
    for _ in range(2):
        registry = op(b, "set", ids=[STREAM], group=gid, remember=True)
    rules = next(g for g in registry.groups if g.id == gid).rules
    assert rules == ({"type": "cwd_prefix", "host": "box1", "value": "~/src/demo-project"},)


def test_new_takes_an_unused_colour(b: FixtureBackend) -> None:
    colours = [g.colour for g in op(b, "new", name="c").groups]
    assert len(set(colours)) == len(colours)


def test_a_project_has_a_place_and_takes_it_along(b: FixtureBackend) -> None:
    placed = op(b, "layout", layouts={"p-docs": {"x": 30, "y": -10}})
    assert placed.layout["p-docs"].x == 30.0
    again = op(b, "layout", layouts={"p-docs": {"x": 30, "y": -10}})
    assert again.layout_rev == placed.layout_rev
    gone = op(b, "project", action="rm", project="p-docs")
    assert "p-docs" not in gone.layout and gone.layout_rev == placed.layout_rev
    made = op(b, "project", action="new", name="docs", group=DOCS, members=[STREAM])
    assert [p.id for p in made.projects][-1] == "p-docs-2"  # ids are never reused


def test_a_project_of_the_ungrouped(b: FixtureBackend) -> None:
    made = op(b, "project", action="new", name="loose", group="__none", members=[QUESTION])
    assert project(b, "p-loose").group == "__none"
    assert made.assign.get(QUESTION) == b.groups().assign.get(QUESTION)


def test_start_into_a_project_by_name(b: FixtureBackend) -> None:
    card = b.start(StartSpec("claude", "~", PERSON, join_project="Docs"))
    assert (card.project_id, card.group_id) == ("p-docs", DOCS)
    op(b, "project", action="new", name="docs", group=DEMO, members=[STREAM])
    cards = len(b.fleet(all=True).cards)
    with pytest.raises(Refused):
        b.start(StartSpec("claude", "~", PERSON, join_project="docs"))
    assert len(b.fleet(all=True).cards) == cards  # nothing was started


@pytest.mark.parametrize(
    "fields",
    [
        {"cwd": "~", "worktree": "side"},
        {"cwd": "~/src/demo-project", "worktree": "..."},
        {"cwd": "~/src/demo-project", "worktree": "side", "resume": "abc"},
    ],
)
def test_no_worktree(b: FixtureBackend, fields: dict) -> None:
    with pytest.raises(Refused):
        b.start(StartSpec("claude", actor=PERSON, **fields))


def test_a_worktree_from_below_the_top(b: FixtureBackend) -> None:
    card = b.start(StartSpec("claude", "~/src/demo-project/src", PERSON, worktree="x"))
    assert card.cwd == "/home/alice/src/demo-project-wt-x"
    assert b.agent(card.ref).record["project"] == "demo-project"


def test_reset_restores_groups_and_revisions(b: FixtureBackend) -> None:
    op(b, "rm", group=DOCS, yes=True)
    b.reset(0)
    registry = b.groups()
    assert DOCS in [g.id for g in registry.groups]
    assert (registry.rev, registry.projects_rev, registry.layout_rev) == (1, 1, 1)


def test_a_merged_group_is_gone_into_its_target(b: FixtureBackend) -> None:
    first, second = DOCS, DEMO
    registry = op(b, "merge", from_group=first, into=second)
    assert registry.gone[first] == second
    op(b, "new", name="later")  # a later operation keeps it
    assert b.group_op("new", {"name": "more"}, PERSON, None).gone[first] == second
