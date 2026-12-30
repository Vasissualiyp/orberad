"""Group operations of the fixture: the shared implementation in agentctl_core.groups over the
made-up world."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentctl_core.groups.ops import UNGROUPED, State, apply_op
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Actor, Group, Registry
from agentctl_core.web.fixture.views import api

__all__ = ["UNGROUPED", "GroupOps"]


class GroupOps:
    """Mixed into FixtureBackend, which holds the world."""

    @api
    def group_op(
        self, op: str, args: Mapping[str, Any], actor: Actor, expect_rev: int | None
    ) -> Registry:
        state = self.state()
        done = apply_op(
            state,
            op,
            args,
            now=self.stamp(),
            actor=actor,
            find=self.find,
            expect_rev=expect_rev,
        )
        if done is not state:
            self.put_state(done)
            self.bump()
            self.emit("group.changed", {"rev": self.groups_rev})
        return self.registry()

    def apply_whole(self, op: str, change: Any) -> None:
        """Do all of `change` or none of it; move the revisions of what it changed."""
        world = self.world
        names = ("groups", "assign", "projects", "layout")
        before = {n: dict(getattr(world, n)) for n in names}
        removed = set(self.removed_groups), set(self.removed_projects)
        merged = dict(self.merged_into)
        try:
            change()
        except Exception:
            for name, value in before.items():
                setattr(world, name, value)
            self.removed_groups, self.removed_projects = removed
            self.merged_into = merged
            raise
        changed = {n for n in names if getattr(world, n) != before[n]}
        if not changed:
            return
        if changed & {"groups", "assign"}:
            self.groups_rev += 1
        if "projects" in changed:
            self.projects_rev += 1
        if op == "layout":  # a removed circle takes its place along without a new layout
            self.layout_rev += 1
        self.bump()
        self.emit("group.changed", {"rev": self.groups_rev})

    def group_of(self, gid: Any) -> Group:
        group = self.world.groups.get(gid) if isinstance(gid, str) else None
        if group is None:
            raise NotFound(f"no group {gid!r}")
        return group

    def state(self) -> State:
        """The world as the shared operations read it."""
        return State(self.registry(), self.gone())

    def put_state(self, state: State) -> None:
        reg, world = state.registry, self.world
        world.groups = {g.id: g for g in reg.groups}
        world.assign = {ref: a.group for ref, a in reg.assign.items()}
        world.projects = {p.id: p for p in reg.projects}
        world.layout = dict(reg.layout)
        self.groups_rev, self.projects_rev = reg.rev, reg.projects_rev
        self.layout_rev = reg.layout_rev
        self.removed_groups = {k for k in state.gone if k.startswith("g-")}
        self.removed_projects = {k for k in state.gone if k.startswith("p-")}
        self.merged_into = {k: v for k, v in state.gone.items() if v}
