"""The group operations of the backend contract; part of `BackendContract`.

Each case starts from whatever groups the backend already has and makes its own."""

from __future__ import annotations

from typing import Any

import pytest

from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import Actor, Card, Group, Project, Registry, StartSpec

_PERSON = Actor("web", human=True, via="click")
_VIEWER = Actor("web", human=True, via="click", role="viewer")


class GroupContract:
    """Mixed into BackendContract, which gives `has`, `started`, `kind` and `start_cwd`."""

    def repo_cwd(self) -> str | None:
        """A directory inside a git repository, for starts in a new worktree."""
        return None

    def op(self, backend: Any, name: str, expect: int | None = None, /, **args: Any) -> Registry:
        return backend.group_op(name, args, _PERSON, expect)

    def group(self, backend: Any, name: str, **args: Any) -> Group:
        made = self.op(backend, "new", name=name, **args)
        return next(g for g in made.groups if g.name == name)

    def project(self, backend: Any, name: str, group: str, *members: str) -> Project:
        made = self.op(
            backend, "project", action="new", name=name, group=group, members=list(members)
        )
        return next(p for p in made.projects if p.name == name and p.group == group)

    def card_of(self, backend: Any, ref: str) -> Card:
        return backend.agent(ref).card

    def refused(self, backend: Any, code: str, name: str, /, **args: Any) -> None:
        before = backend.groups()
        with pytest.raises(Refused) as caught:
            self.op(backend, name, **args)
        assert caught.value.code == code
        after = backend.groups()
        assert (after.groups, after.projects, after.assign) == (
            before.groups,
            before.projects,
            before.assign,
        )

    # -- groups

    def test_group_new_and_revisions(self, backend: Any) -> None:
        self.has("group_op", "groups")
        rev = backend.groups().rev
        made = self.op(backend, "new", rev, name="One", colour=42, description="first")
        assert from_dict(Registry, to_dict(made)) == made
        group = next(g for g in made.groups if g.name == "One")
        assert made.rev > rev and group.colour == 42 and group.description == "first"
        with pytest.raises(Conflict) as caught:
            self.op(backend, "new", rev, name="Two")
        assert caught.value.current == made.rev
        self.refused(backend, "bad_request", "new", name="one")
        self.op(backend, "rm", group=group.id)
        assert group.id not in [g.id for g in backend.groups().groups]
        assert self.group(backend, "One").id != group.id  # ids are never reused

    def test_group_set_and_auto(self, backend: Any) -> None:
        self.has("group_op", "groups")
        ref = self.started(backend).ref
        gid = self.group(backend, "Set").id
        moved = self.op(backend, "set", ids=[ref], group=gid)
        assert moved.assign[ref].group == gid and moved.assign[ref].source == "manual"
        assert self.card_of(backend, ref).group_id == gid
        released = self.op(backend, "set", ids=[ref], auto=True)
        assert released.assign.get(ref) is None or released.assign[ref].source != "manual"
        self.refused(backend, "bad_request", "set", ids=[ref])
        with pytest.raises(NotFound):
            self.op(backend, "set", ids=["box9/nobody"], group=gid)

    def test_group_rename_describe_rules(self, backend: Any) -> None:
        self.has("group_op", "groups")
        gid = self.group(backend, "Old").id

        def now(registry: Registry) -> Group:
            return next(g for g in registry.groups if g.id == gid)

        renamed = now(self.op(backend, "rename", group=gid, new_name="New", colour=7))
        assert (renamed.name, renamed.colour) == ("New", 7)
        told = now(self.op(backend, "describe", group=gid, description="d", keywords=["a", "b"]))
        assert (told.description, told.keywords) == ("d", ("a", "b"))
        rule = {"type": "cwd_prefix", "value": "~/src/example/"}
        added = self.op(backend, "rule", group=gid, action="add", rule=rule)
        assert now(added).rules == ({"type": "cwd_prefix", "host": "*", "value": "~/src/example"},)
        assert self.op(backend, "rule", group=gid, action="add", rule=rule).rev == added.rev
        assert now(self.op(backend, "rule", group=gid, action="rm", rule=rule)).rules == ()
        with pytest.raises(NotFound):
            self.op(backend, "rule", group=gid, action="rm", rule=rule)

    def test_group_merge(self, backend: Any) -> None:
        self.has("group_op", "groups")
        ref = self.started(backend).ref
        rule = {"type": "project", "value": "demo"}
        source = self.group(backend, "From", rules=[rule]).id
        target = self.group(backend, "Into").id
        self.op(backend, "set", ids=[ref], group=source)
        project = self.project(backend, "carried", source, ref)
        self.refused(backend, "bad_request", "merge", from_group=source, into=source)
        merged = self.op(backend, "merge", from_group=source, into=target)
        assert source not in [g.id for g in merged.groups]
        assert merged.assign[ref].group == target
        assert [p.group for p in merged.projects if p.id == project.id] == [target]
        assert next(g for g in merged.groups if g.id == target).rules[0]["value"] == "demo"

    def test_group_rm_asks_when_it_has_members(self, backend: Any) -> None:
        self.has("group_op", "groups")
        ref = self.started(backend).ref
        gid = self.group(backend, "Full").id
        self.op(backend, "set", ids=[ref], group=gid)
        project = self.project(backend, "inside", gid, ref)
        self.refused(backend, "confirm_required", "rm", group=gid)
        gone = self.op(backend, "rm", group=gid, yes=True)
        assert gid not in [g.id for g in gone.groups]
        assert project.id not in [p.id for p in gone.projects]
        assert self.card_of(backend, ref).group_id is None

    def test_group_order_and_reorder(self, backend: Any) -> None:
        self.has("group_op", "groups")
        a, b = self.group(backend, "A").id, self.group(backend, "B").id
        first = self.op(backend, "order", group=b, n=-5)
        assert first.groups[0].id == b
        turned = self.op(backend, "reorder", ids=[a, b])
        assert [g.id for g in turned.groups][:2] == [a, b]
        assert [g.order for g in turned.groups] == list(range(1, len(turned.groups) + 1))

    def test_group_layout(self, backend: Any) -> None:
        self.has("group_op", "groups")
        gid = self.group(backend, "Placed").id
        before = backend.groups()
        patch = {gid: {"x": 1.25, "y": -2}, "__none": {"x": 0, "y": 0, "r": 90}, "g-gone": None}
        placed = self.op(backend, "layout", before.layout_rev, layouts=patch)
        assert placed.layout_rev > before.layout_rev and placed.rev == before.rev
        assert (placed.layout[gid].y, placed.layout["__none"].r) == (-2.0, 90.0)
        with pytest.raises(Conflict):
            self.op(backend, "layout", before.layout_rev, layouts=patch)
        self.refused(backend, "bad_request", "layout", layouts={gid: {"x": "1", "y": 0}})
        self.refused(backend, "bad_request", "layout", reset=True, layouts=patch)
        assert gid not in self.op(backend, "layout", layouts={gid: None}).layout
        assert self.op(backend, "layout", reset=True).layout == {}

    def test_group_refusals(self, backend: Any) -> None:
        self.has("group_op", "groups")
        self.refused(backend, "bad_request", "fly")
        self.refused(backend, "bad_request", "new", name="x", shape="round")
        self.refused(backend, "bad_request", "new", name="")
        with pytest.raises(Refused) as caught:
            backend.group_op("new", {"name": "x"}, _VIEWER, None)
        assert caught.value.code == "viewer"

    # -- projects

    def test_project_members_and_revision(self, backend: Any) -> None:
        self.has("group_op", "groups")
        one, two = self.started(backend).ref, self.started(backend).ref
        gid = self.group(backend, "Home").id
        before = backend.groups()
        first = self.project(backend, "first", gid, one, two)
        made = backend.groups()
        assert made.projects_rev > before.projects_rev and made.rev == before.rev
        assert self.card_of(backend, one).project_id == first.id
        with pytest.raises(Conflict):
            self.op(backend, "project", before.projects_rev, action="rm", project=first.id)
        second = self.project(backend, "second", gid, two)  # an agent is in one project
        members = {p.id: p.members for p in backend.groups().projects}
        assert members[first.id] == (one,) and members[second.id] == (two,)
        left = self.op(backend, "project", action="remove", project=first.id, members=[one])
        assert first.id not in [p.id for p in left.projects]  # empty projects disappear
        joined = self.op(backend, "project", action="add", project=second.id, members=[one])
        assert next(p for p in joined.projects if p.id == second.id).members == (two, one)
        gone = self.op(backend, "project", action="rm", project=second.id)
        assert second.id not in [p.id for p in gone.projects]
        assert self.card_of(backend, one).project_id is None

    def test_project_master_folding_rename_move(self, backend: Any) -> None:
        self.has("group_op", "groups")
        one, two = self.started(backend).ref, self.started(backend).ref
        gid, other = self.group(backend, "Here").id, self.group(backend, "There").id
        pid = self.project(backend, "p", gid, one).id

        def act(action: str, /, **args: Any) -> Project:
            done = self.op(backend, "project", action=action, project=pid, **args)
            return next(p for p in done.projects if p.id == pid)

        led = act("master", master=two)  # a master from outside joins
        assert led.master == two and two in led.members
        assert act("master", master=None).master is None
        assert act("master", master=two).master == two
        assert act("remove", members=[two]).master is None
        assert act("collapse").collapsed
        assert not act("collapse", collapsed=False).collapsed
        many = self.op(backend, "project", action="collapse_many", projects=[pid, "p-gone"])
        assert next(p for p in many.projects if p.id == pid).collapsed
        renamed = act("rename", name="q", colour=9)
        assert (renamed.name, renamed.colour) == ("q", 9)
        assert act("rename", name="q", colour="inherit").colour is None
        assert act("move", group=other).group == other
        self.refused(
            backend, "bad_request", "project", action="new", name="e", group=gid, members=[]
        )
        self.refused(backend, "bad_request", "project", action="melt")

    # -- starting into a project or a worktree

    def _start_or_skip(self, backend: Any, **fields: Any) -> Card:
        cwd = fields.pop("cwd", self.start_cwd())
        try:
            return backend.start(StartSpec(self.kind, cwd, _PERSON, **fields))
        except Refused as error:
            if error.code != "planned":
                raise
            pytest.skip(f"planned: {error.text}")

    def test_start_into_a_project(self, backend: Any) -> None:
        self.has("group_op", "groups")
        ref = self.started(backend).ref
        gid = self.group(backend, "Crew").id
        pid = self.project(backend, "crew", gid, ref).id
        card = self._start_or_skip(backend, join_project=pid)
        assert (card.project_id, card.group_id) == (pid, gid)
        with pytest.raises(NotFound):
            self._start_or_skip(backend, join_project="p-nothing")

    def test_start_in_a_new_worktree(self, backend: Any) -> None:
        cwd = self.repo_cwd()
        if cwd is None:
            pytest.skip("no repository to start in")
        card = self._start_or_skip(backend, cwd=cwd, worktree="side line")
        assert card.branch == "agent/side-line" and card.cwd.endswith("-wt-side-line")
