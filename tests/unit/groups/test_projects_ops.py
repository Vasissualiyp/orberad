from __future__ import annotations

from typing import Any

import pytest

from agentctl_core.groups import ops, projects
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, Agent, Project, Registry

PERSON = Actor("web", human=True, via="click")
A, B, C, D = (f"box1/fake-{n}" for n in "abcd")
SUB = "box1/fake-sub-1"
RECORDS = {ref: Agent(key=ref.split("/")[1], host="box1", kind="fake") for ref in (A, B, C, D)}
RECORDS[SUB] = Agent(key="fake-sub-1", host="box1", kind="fake", parent="fake-a")


def find(ref: str) -> Agent:
    if ref not in RECORDS:
        raise NotFound(f"no agent {ref!r}")
    return RECORDS[ref]


class World:
    def __init__(self) -> None:
        self.state = ops.empty()
        for name in ("one", "two"):
            self.run("new", name=name)

    def run(self, op: str, /, **args: Any) -> Registry:
        self.state = ops.apply_op(
            self.state, op, args, now="2026-01-02T10:00:00Z", actor=PERSON, find=find
        )
        return self.state.registry

    def act(self, action: str, /, **args: Any) -> Registry:
        return self.run("project", action=action, **args)

    def new(self, name: str, *members: str, group: str = "g-one", **args: Any) -> str:
        reg = self.act("new", name=name, group=group, members=list(members), **args)
        return reg.projects[-1].id

    def members(self) -> dict[str, tuple[str, ...]]:
        return {p.id: p.members for p in self.state.registry.projects}

    def project(self, pid: str) -> Project:
        return next(p for p in self.state.registry.projects if p.id == pid)


@pytest.fixture
def world() -> World:
    return World()


def test_one_project_per_agent_and_empty_vanish(world: World) -> None:
    first = world.new("first", A, B)
    world.run("layout", layouts={first: {"x": 1, "y": 1}})
    second = world.new("second", B)
    assert world.members() == {first: (A,), second: (B,)}
    reg = world.act("add", project=second, members=[A])
    assert world.members() == {second: (B, A)} and first not in reg.layout
    assert world.state.gone[first] is None and reg.layout_rev == 1
    assert world.new("first", C) == "p-first-2"  # ids are never reused


def test_add_idempotent_remove_detaches(world: World) -> None:
    pid = world.new("p", A, B)
    before = world.state
    world.act("add", project=pid, members=[B, A, A])
    assert world.state is before
    world.act("remove", project=pid, members=[A, C])
    assert world.members() == {pid: (B,)}
    assert world.act("remove", project=pid, members=[B]).projects == ()


def test_master_rules(world: World) -> None:
    first = world.new("first", A, B, master=A)
    second = world.new("second", C)
    world.act("master", project=second, master=B)  # from outside: joins, and leaves the other
    assert world.members() == {first: (A,), second: (C, B)}
    assert world.project(second).master == B
    world.act("remove", project=second, members=[B])
    assert world.project(second).master is None and world.project(second).members == (C,)
    assert world.project(first).master == A
    world.act("add", project=second, members=[A])  # a master that leaves is cleared
    assert world.members() == {second: (C, A)} and world.project(second).master is None
    with pytest.raises(Refused):
        world.new("third", D, master=A)


def test_collapse_many_only_named_and_differing(world: World) -> None:
    ids = [world.new(name, ref) for name, ref in (("x", A), ("y", B), ("z", C))]
    rev = world.act("collapse", project=ids[0]).projects_rev
    reg = world.act("collapse_many", projects=[ids[0], ids[1], "p-gone"])
    assert [p.collapsed for p in reg.projects] == [True, True, False]
    assert reg.projects_rev == rev + 1
    before = world.state
    world.act("collapse_many", projects=ids[:2])
    assert world.state is before
    reg = world.act("collapse_many", projects=ids, collapsed=False)
    assert not any(p.collapsed for p in reg.projects)


def test_projects_in_ungrouped_and_names_per_group(world: World) -> None:
    loose = world.new("same", A, group="__none")
    one = world.new("same", B)
    two = world.new("same", C, group="g-two")
    assert [p.group for p in world.state.registry.projects] == ["__none", "g-one", "g-two"]
    assert len({loose, one, two}) == 3 and world.state.registry.assign == {}
    for group in ("__none", "g-one"):
        with pytest.raises(Refused):
            world.new("SAME", D, group=group)
    with pytest.raises(NotFound):
        world.new("p", D, group="g-none")


def test_move_refuses_name_clash(world: World) -> None:
    one = world.new("p", A)
    world.new("P", B, group="g-two")
    before = world.state
    with pytest.raises(Refused):
        world.act("move", project=one, group="g-two")
    assert world.state is before
    reg = world.act("move", project=one, group="__none")
    assert world.project(one).group == "__none" and reg.assign == {}


def test_rename_keeps_drops_or_sets_the_colour(world: World) -> None:
    pid = world.new("p", A)
    world.act("rename", project=pid, name="q", colour=9)
    world.act("rename", project=pid, name=" r ")
    assert (world.project(pid).name, world.project(pid).colour) == ("r", 9)
    world.act("rename", project=pid, name="r", colour="inherit")
    assert world.project(pid).colour is None


def test_find_project_id_name_ambiguous_full(world: World) -> None:
    one = world.new("app", A)
    two = world.new("App", B, group="g-two")
    reg = world.state.registry
    assert projects.find_project(reg, one).id == one
    assert projects.find_project(reg, "APP", group="g-two").id == two
    assert projects.find_project(reg, one, group="g-two").id == one  # an id needs no group
    with pytest.raises(Refused, match="several projects are named 'app': give the id"):
        projects.find_project(reg, "app")
    with pytest.raises(NotFound, match="no project 'site'"):
        projects.find_project(reg, "site")
    full = Project("p-full", "full", "g-one", tuple(f"box1/fake-{n}" for n in range(100)))
    with pytest.raises(Refused, match="a project holds at most 100 agents"):
        projects.find_project(Registry(projects=(full,)), "full")
    with pytest.raises(Refused, match="a project holds at most 100 agents"):
        projects.join(Registry(projects=(full,)), "p-full", [A])


def test_join_returns_removed_ids(world: World) -> None:
    one, two = world.new("one", A), world.new("two", B, C)
    world.run("layout", layouts={one: {"x": 0, "y": 0}})
    reg = world.state.registry
    joined, gone = projects.join(reg, two, [A, A])
    assert gone == (one,) and one not in joined.layout and joined.projects[0].members == (B, C, A)
    assert (joined.rev, joined.projects_rev) == (reg.rev, reg.projects_rev)
    assert one in reg.layout and len(reg.projects) == 2  # the input is left alone
    left, gone = projects.take_out(reg, [A, B, C], keep=one)
    assert gone == (two,) and [p.id for p in left.projects] == [one]
    assert left.projects[0].members == (A,)
    with pytest.raises(NotFound):
        projects.join(reg, "p-none", [A])


def test_subagent_refused_in_add_new_master(world: World) -> None:
    pid = world.new("p", A)
    before = world.state
    for action, args in (
        ("add", {"project": pid, "members": [B, SUB]}),
        ("new", {"name": "q", "group": "g-one", "members": [SUB]}),
        ("new", {"name": "q", "group": "g-one", "members": [B], "master": SUB}),
        ("master", {"project": pid, "master": SUB}),
    ):
        with pytest.raises(Refused) as caught:
            world.act(action, **args)
        assert caught.value.code == "subagent" and world.state is before


@pytest.mark.parametrize("action", ["melt", None, ["new"]])
def test_unknown_action_refused(world: World, action: Any) -> None:
    with pytest.raises(Refused):
        world.run("project", action=action)
