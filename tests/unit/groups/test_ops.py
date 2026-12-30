from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from agentctl_core.groups import ops
from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent, Card, Registry
from agentctl_core.testing.group_contract import GroupContract

PERSON = Actor("web", human=True, via="click")
CORE = Actor("core", human=False, agent="box1/fake-lead")
VIEWER = Actor("web", human=True, via="click", role="viewer")


def stamp(minute: int) -> str:
    return f"2026-01-02T10:{minute:02d}:00Z"


class World:
    """One State and some records, changed only through apply_op."""

    def __init__(self, *records: Agent) -> None:
        self.records = {ids.ref(r.host, r.key): r for r in records}
        self.state = ops.empty(stamp(0))

    def find(self, ref: str) -> Agent:
        if ref not in self.records:
            raise NotFound(f"no agent {ref!r}")
        return self.records[ref]

    def run(
        self,
        op: str,
        /,
        args: Mapping[str, Any] | None = None,
        *,
        actor: Actor = PERSON,
        now: str = stamp(1),
        expect: int | None = None,
        rule_types: tuple[str, ...] = ops.RULE_TYPES,
        **more: Any,
    ) -> Registry:
        self.state = ops.apply_op(
            self.state,
            op,
            {**(args or {}), **more},
            now=now,
            actor=actor,
            find=self.find,
            expect_rev=expect,
            rule_types=rule_types,
        )
        return self.state.registry

    def group(self, name: str, **more: Any) -> str:
        return next(g.id for g in self.run("new", name=name, **more).groups if g.name == name)


def rec(key: str, **fields: Any) -> Agent:
    fields.setdefault("cwd", "/home/alice/src/app")
    return Agent(key=key, host="box1", kind="fake", **fields)


A, B = "box1/fake-a", "box1/fake-b"


@pytest.fixture
def world() -> World:
    return World(rec("fake-a"), rec("fake-b", extra={"git_common": "/home/alice/src/app/.git"}))


# -- the contract


class PureBackend(World):
    """What GroupContract calls, over apply_op alone."""

    def __init__(self) -> None:
        super().__init__()

    def group_op(
        self, op: str, args: Mapping[str, Any], actor: Actor, expect_rev: int | None
    ) -> Registry:
        return self.run(op, args, actor=actor, expect=expect_rev)

    def groups(self) -> Registry:
        return self.state.registry

    def agent(self, ref: str) -> Any:
        rec = self.find(ref)
        reg, assigned = self.groups(), self.groups().assign.get(ref)
        card = Card(
            ref,
            rec.host,
            rec.key,
            ids.sid(rec.host, rec.key),
            rec.kind,
            rec.state,
            rec.state,
            rec.state_since,
            group_id=assigned.group if assigned else None,
            project_id=next((p.id for p in reg.projects if ref in p.members), None),
        )
        return SimpleNamespace(card=card)


class TestPureContract(GroupContract):
    kind = "fake"
    # starting is no group operation: the store's suite runs these through groups.start
    test_start_into_a_project = None
    test_start_in_a_new_worktree = None

    @pytest.fixture
    def backend(self) -> PureBackend:
        return PureBackend()

    def has(self, *names: str) -> None:
        pass

    def start_cwd(self) -> str:
        return "~"

    def started(self, backend: PureBackend) -> Card:
        key = f"fake-{len(backend.records)}"
        backend.records[f"box1/{key}"] = rec(key)
        return backend.agent(f"box1/{key}").card


# -- beyond the contract


def test_unchanged_op_returns_same_object_and_moves_no_revision(world: World) -> None:
    gid = world.group("One", rules=[{"type": "project", "value": "app"}])
    world.run("project", action="new", name="p", group=gid, members=[A])
    world.run("layout", layouts={gid: {"x": 1, "y": 2}})
    before = world.state
    for op, args in (
        ("rename", {"group": gid, "new_name": "One"}),
        ("order", {"group": gid, "n": 1}),
        ("rule", {"group": gid, "action": "add", "rule": {"type": "project", "value": "app"}}),
        ("set", {"ids": [A], "auto": True}),
        ("layout", {"layouts": {gid: {"x": 1, "y": 2}, "g-none": {"x": 0, "y": 0}}}),
        ("project", {"action": "add", "project": "p-p", "members": [A]}),
        ("project", {"action": "collapse", "project": "p-p", "collapsed": False}),
    ):
        world.run(op, args, now=stamp(5))
        assert world.state is before, op


def test_refused_op_changes_nothing(world: World) -> None:
    gid, other = world.group("One"), world.group("Two")
    world.run("project", action="new", name="p", group=gid, members=[A])
    before = world.state
    snapshot = repr(before)
    for op, args in (
        ("reorder", {"ids": [other, "g-none"]}),
        ("set", {"ids": [A, "box1/nobody"], "group": gid}),
        ("layout", {"layouts": {gid: {"x": 9, "y": 9}, other: {"x": "no", "y": 0}}}),
        ("project", {"action": "new", "name": "p", "group": gid, "members": [B]}),
        ("project", {"action": "master", "project": "p-p", "master": "box1/nobody"}),
    ):
        with pytest.raises((Refused, NotFound)):
            world.run(op, args)
        assert world.state is before and repr(before) == snapshot, op


def test_ids_never_reused_after_rm_and_merge(world: World) -> None:
    colours = [world.run("new", name=name).groups[-1].colour for name in ("a", "b", "c")]
    assert colours == list(ops.PALETTE[:3])
    world.run("rm", group="g-a")
    world.run("merge", from_group="g-b", into="g-c")
    assert [world.group("a"), world.group("b")] == ["g-a-2", "g-b-2"]
    assert world.state.registry.groups[-1].colour not in colours[2:]


def test_new_takes_the_palette_in_turn_when_all_are_used() -> None:
    world = World()
    for n in range(len(ops.PALETTE) + 2):
        world.group(f"g{n}")
    assert world.state.registry.groups[-1].colour in ops.PALETTE


def test_merge_records_gone_and_follow(world: World) -> None:
    a, b, c = world.group("a"), world.group("b"), world.group("c")
    world.run("set", ids=[A], group=a)
    world.run("merge", from_group=a, into=b)
    world.run("merge", from_group=b, into=c)
    gone = world.state.gone
    assert world.state.registry.gone == gone == {a: b, b: c}  # plugins read it in the view
    assert world.state.registry.assign[A].group == c
    assert [ops.follow(gone, a), ops.follow(gone, c)] == [c, c]
    world.run("rm", group=c, yes=True)
    assert ops.follow(world.state.gone, a) is None
    assert ops.follow({"g-x": "g-y", "g-y": "g-x"}, "g-x") is None


def test_merge_keeps_how_and_when_an_agent_was_assigned(world: World) -> None:
    a, b = world.group("a"), world.group("b")
    old = world.run("set", ids=[A], group=a, source="inherit", why="started", actor=CORE).assign[A]
    new = world.run("merge", from_group=a, into=b, now=stamp(9)).assign[A]
    assert (new.group, new.source, new.why, new.at) == (b, "inherit", "started", old.at)


def test_later_manual_at_wins(world: World) -> None:
    a, b = world.group("a"), world.group("b")
    world.run("set", ids=[A], group=a, now=stamp(10))
    held = world.state
    world.run("set", ids=[A], group=b, now=stamp(5))  # a replayed older move loses
    world.run("set", ids=[A], auto=True, now=stamp(5))
    world.run("set", ids=[A], group=b, source="inherit", actor=CORE, now=stamp(5))
    assert world.state is held
    reg = world.run("set", ids=[A, B], group=b, remember=True, now=stamp(5))
    assert (reg.assign[A].group, reg.assign[B].group) == (a, b)  # the others still move
    assert [r["type"] for r in reg.groups[1].rules] == ["git_common"]
    assert world.run("set", ids=[A], group=b, now=stamp(11)).assign[A].group == b


def test_setting_the_same_group_again_renews_the_time(world: World) -> None:
    a, b = world.group("a"), world.group("b")
    world.run("set", ids=[A], group=a, now=stamp(10))
    world.run("set", ids=[A], group=a, now=stamp(30))
    assert world.run("set", ids=[A], group=b, now=stamp(20)).assign[A].group == a


def test_set_records_who_and_why(world: World) -> None:
    gid = world.group("a")
    hand = world.run("set", ids=[A, A], group=gid).assign[A]
    assert (hand.source, hand.why, hand.by, hand.at) == ("manual", "set by hand", "web", stamp(1))
    made = world.run("set", ids=[B], group=gid, source="auto", why="w", actor=CORE).assign[B]
    assert (made.source, made.why, made.by) == ("auto", "w", "box1/fake-lead")
    assert world.run("set", ids=[A, B], auto=True, now=stamp(2)).assign == {}


def test_inherit_source_only_for_core(world: World) -> None:
    gid = world.group("a")
    for more in ({"source": "inherit"}, {"source": "manual"}, {"why": "because"}):
        with pytest.raises(Refused) as caught:
            world.run("set", {"ids": [A], "group": gid, **more})
        assert caught.value.code == "bad_request"
    for more in ({"source": "rule"}, {"why": "w" * 121}, {"why": 3}):
        with pytest.raises(Refused):
            world.run("set", {"ids": [A], "group": gid, **more}, actor=CORE)


PLUGIN = Actor("plugin:auto-group", human=False)


def test_a_plugin_sets_auto_only_and_never_over_a_move_by_hand(world: World) -> None:
    a, b = world.group("a"), world.group("b")
    world.run("set", ids=[A], group=a, now=stamp(1))  # by hand
    reg = world.run("set", ids=[A, B], group=b, source="auto", why="same repo", actor=PLUGIN)
    assert reg.assign[A].source == "manual" and reg.assign[A].group == a  # skipped
    made = reg.assign[B]
    assert (made.group, made.source, made.why, made.by) == (
        b,
        "auto",
        "same repo",
        "plugin:auto-group",
    )
    for more in ({"source": "manual"}, {"source": "inherit"}, {"why": "w"}):
        with pytest.raises(Refused):
            world.run("set", {"ids": [B], "group": a, **more}, actor=PLUGIN)
    with pytest.raises(Refused):
        world.run("new", name="c", source="auto", actor=PLUGIN)
    with pytest.raises(Refused):  # another surface may not
        world.run("set", ids=[B], group=a, source="auto", actor=Actor("mcp", agent="box1/x"))
    assert world.run("set", ids=[A], group=b, now=stamp(3)).assign[A].source == "manual"


def test_new_from_core_does_not_bring_a_removed_group_back(world: World) -> None:
    with pytest.raises(Refused):
        world.run("new", name="app", source="auto")
    made = world.run("new", name="app", source="auto", actor=CORE).groups[0]
    assert (made.id, made.source) == ("g-app", "auto")
    world.run("rm", group="g-app")
    with pytest.raises(Refused, match="was removed"):
        world.run("new", name="App", source="auto", actor=CORE)
    with pytest.raises(Refused):
        world.run("new", name="other", source="rule", actor=CORE)
    assert world.group("app") == "g-app-2"  # a person may


def test_remember_git_common_or_cwd_prefix() -> None:
    world = World(
        rec("fake-a"),
        rec("fake-b", extra={"git_common": "/home/alice/src/app/.git"}),
        rec("fake-c", cwd="/root"),
        rec("fake-d", cwd="/srv/site"),
        rec("fake-e", cwd=""),
    )
    gid = world.group("a")
    for _ in range(2):
        reg = world.run("set", ids=list(world.records), group=gid, remember=True, now=stamp(2))
    assert [(r["type"], r["host"], r["value"]) for r in reg.groups[0].rules] == [
        ("cwd_prefix", "box1", "~/src/app"),
        ("git_common", "box1", "/home/alice/src/app/.git"),
        ("cwd_prefix", "box1", "~"),
        ("cwd_prefix", "box1", "/srv/site"),
    ]


def test_layout_never_moves_rev_and_membership_never_moves_layout_rev(world: World) -> None:
    gid = world.group("a")
    placed = world.run("layout", layouts={gid: {"x": 1, "y": 1}, "__none": {"x": 2, "y": 2}})
    assert (placed.rev, placed.layout_rev, placed.layout[gid].by) == (1, 1, "web")
    world.run("set", ids=[A], group=gid)
    world.run("rename", group=gid, new_name="b")
    other = world.group("c")
    moved = world.state.registry
    assert (moved.rev, moved.layout_rev) == (4, 1)
    merged = world.run("merge", from_group=gid, into=other)  # the circle takes its place along
    assert gid not in merged.layout and (merged.rev, merged.layout_rev) == (5, 1)


@pytest.mark.parametrize(
    "layouts",
    [
        {"g-a": 5},
        {"g-a": {"x": 1}},
        {"g-a": {"x": "a", "y": 1}},
        {"g-a": {"x": True, "y": 1}},
        {"g-a": {"x": float("nan"), "y": 1}},
        {"g-a": {"x": float("inf"), "y": 1}},
        {"g-a": {"x": 10**400, "y": 1}},
        {"g-a": {"x": 100001, "y": 0}},
        {"g-a": {"x": 0, "y": -100001}},
        {"g-a": {"x": 0, "y": 0, "r": 39}},
        {"g-a": {"x": 0, "y": 0, "r": 2001}},
        {"g-a": {"x": 0, "y": 0, "r": "big"}},
        [],
        "x",
        {f"g-{i}": {"x": 0, "y": 0} for i in range(301)},
    ],
)
def test_layout_validation_table(layouts: Any) -> None:
    world = World()
    world.group("a")
    before = world.state
    with pytest.raises(Refused) as caught:
        world.run("layout", layouts=layouts)
    assert caught.value.code == "bad_request" and world.state is before


def test_layout_edges_are_accepted() -> None:
    world = World()
    gid = world.group("a")
    place = {"x": 100000, "y": -100000, "r": 40, "junk": 1}
    assert world.run("layout", layouts={gid: place}).layout[gid].r == 40.0
    assert world.run("layout", layouts={gid: {"x": 0, "y": 0, "r": 2000}}).layout[gid].r == 2000.0


def test_expect_rev_per_revision(world: World) -> None:
    gid = world.group("a")
    world.run("project", action="new", name="p", group=gid, members=[A])
    world.run("project", action="collapse", project="p-p")
    reg = world.state.registry
    assert (reg.rev, reg.projects_rev, reg.layout_rev) == (1, 2, 0)
    for op, args, current in (
        ("describe", {"group": gid, "description": "d"}, 1),
        ("project", {"action": "rm", "project": "p-p"}, 2),
        ("layout", {"reset": True}, 0),
    ):
        with pytest.raises(Conflict) as caught:
            world.run(op, args, expect=current + 1)
        assert caught.value.current == current
        world.run(op, args, expect=current)


def test_viewer_refused(world: World) -> None:
    for op in ("new", "fly"):
        with pytest.raises(Refused) as caught:
            world.run(op, name="x", actor=VIEWER)
        assert caught.value.code == "viewer"


def test_plugin_rule_type_accepted_when_listed(world: World) -> None:
    rule = {"type": "ci.pipeline", "value": "main/"}
    with pytest.raises(Refused):
        world.run("new", name="a", rules=[rule])
    kinds = (*ops.RULE_TYPES, "ci.pipeline")
    reg = world.run("new", name="a", rules=[rule], rule_types=kinds)
    assert reg.groups[0].rules[0] == {**rule, "host": "*"}
    reg = world.run("rule", group="g-a", action="rm", rule=rule, rule_types=kinds)
    assert reg.groups[0].rules == ()
