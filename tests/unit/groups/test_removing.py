"""Taking out what is deleted: core's `set auto` and `project remove` need no living agent."""

from __future__ import annotations

import pytest

from agentctl_core.groups import ops
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Actor, Agent

PERSON = Actor("web", human=True, via="click")
CORE = Actor("core", human=False)
ONE, TWO, GONE = "box1/claude-one", "box1/claude-two", "box1/claude-gone"
NOW = "2026-01-01T00:00:00+00:00"


def living(ref: str) -> Agent:
    if ref in (ONE, TWO):
        return Agent(ref.rpartition("/")[2], "box1", "claude")
    raise NotFound(f"no agent {ref!r}")


def everyone(ref: str) -> Agent:
    return Agent(ref.rpartition("/")[2], "box1", "claude")


def run(state, op, actor=PERSON, find=living, **args):
    return ops.apply_op(state, op, args, now=NOW, actor=actor, find=find)


@pytest.fixture
def state():
    """A group holding an agent that is gone by now, and a project of it and a living one."""
    state = run(ops.empty(), "new", name="lab")
    state = run(state, "set", find=everyone, ids=[ONE, GONE], group="g-lab")
    args = {"action": "new", "name": "crew", "group": "g-lab", "members": [ONE, GONE]}
    return run(state, "project", find=everyone, master=GONE, **args)


def test_core_auto_set_of_a_deleted_ref(state):
    after = run(state, "set", actor=CORE, ids=[GONE], auto=True)
    assert set(after.registry.assign) == {ONE} and after.registry.rev > state.registry.rev
    assert run(after, "set", actor=CORE, ids=[GONE], auto=True) is after


@pytest.mark.parametrize("ids", [[], [1], "box1/x", [""], ["a"] * 201])
def test_core_auto_set_still_checks_the_form(state, ids):
    with pytest.raises(Exception, match="ids must be"):
        run(state, "set", actor=CORE, ids=ids, auto=True)


def test_person_auto_set_still_resolves(state):
    with pytest.raises(NotFound):
        run(state, "set", ids=[GONE], auto=True)


def test_core_set_into_a_group_still_resolves(state):
    with pytest.raises(NotFound):
        run(state, "set", actor=CORE, ids=[GONE], group="g-lab")


def test_project_remove_of_a_deleted_member(state):
    after = run(state, "project", action="remove", project="p-crew", members=[GONE])
    [project] = after.registry.projects
    assert project.members == (ONE,) and project.master is None
    gone = run(after, "project", action="remove", project="p-crew", members=[ONE])
    assert gone.registry.projects == ()


def test_project_remove_of_a_stranger_is_not_found(state):
    for members in ([GONE, "box1/claude-nobody"], ["box1/claude-nobody"]):
        with pytest.raises(NotFound):
            run(state, "project", action="remove", project="p-crew", members=members)
    args = {"action": "remove", "project": "p-crew", "members": [TWO]}
    assert run(state, "project", **args) is state  # a living one that is not a member
