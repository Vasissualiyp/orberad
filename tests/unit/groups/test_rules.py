"""Which group an agent is in, and the fleet with groups on it."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.groups import rules
from agentctl_core.hosts import fleet as hosts_fleet
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import GroupRule
from agentctl_core.model.card import card_of
from agentctl_core.model.types import (
    Agent,
    Assignment,
    Fleet,
    Group,
    LayoutEntry,
    Project,
    Registry,
)
from agentctl_core.testing.agents import make_context


def agent(key: str, cwd: str = "/srv/app", host: str = "box1", **fields: object) -> Agent:
    common = fields.pop("common", None)
    extra = {"git_common": common} if common else {}
    return Agent(f"claude-{key}", host, "claude", cwd=cwd, extra=extra, **fields)


def group(gid: str, *found: dict, order: int = 0, **fields: object) -> Group:
    return Group(gid, gid.removeprefix("g-"), 39, order, rules=found, **fields)


def rule(kind: str, value: str, host: str = "*") -> dict:
    return {"type": kind, "value": value, "host": host}


def manual(gid: str, source: str = "manual") -> Assignment:
    return Assignment(gid, source, "set by hand", "", "web")


def where(rec: Agent, *groups: Group, assign: dict | None = None, others: tuple = ()) -> str | None:
    registry = Registry(groups=groups, assign=assign or {})
    seen = {f"{r.host}/{r.key}": r for r in (rec, *others)}
    found = rules.effective(registry, rec, seen)
    return found.group if found else None


def test_git_common_dir_form_and_host_scope() -> None:
    rec = agent("a", common="/srv/app/.git")
    for value in ("/srv/app", "/srv/app/", "/srv/app/.git"):
        assert rules.matches(rule("git_common", value), rec)
    assert rules.matches(rule("git_common", "/srv/app", "BOX1"), rec)
    assert not rules.matches(rule("git_common", "/srv/app", "box2"), rec)
    assert not rules.matches(rule("git_common", "/srv/ap"), rec)


def test_git_common_worktree_via_extra() -> None:
    worktree = agent("a", "/elsewhere/app-wt-x", common="/srv/app/.git")
    assert rules.matches(rule("git_common", "/srv/app"), worktree)
    assert rules.matches(rule("git_common", "/srv/app"), agent("b", "/srv/app/src"))
    assert not rules.matches(rule("git_common", "/srv/app"), agent("c", "/srv/app-wt-x"))
    at_home = agent("d", common="/home/bob/app/.git")
    assert rules.matches(rule("git_common", "~/app"), at_home)


def test_cwd_prefix_tilde_per_host() -> None:
    wanted = rule("cwd_prefix", "~/src/app/")
    for home in ("/home/alice", "/Users/bob", "/root"):
        assert rules.matches(wanted, agent("a", f"{home}/src/app/sub"))
    assert rules.matches(wanted, agent("a", "/home/alice/src/app"))
    assert not rules.matches(wanted, agent("a", "/home/alice/src/apple"))
    assert not rules.matches(wanted, agent("a", "/srv/src/app"))
    assert not rules.matches(wanted, agent("a", ""))


def test_cwd_prefix_longest_wins() -> None:
    wide = group("g-wide", rule("project", "app"), rule("cwd_prefix", "/srv"), order=1)
    deep = group("g-deep", rule("cwd_prefix", "/srv/app"), order=2)
    assert where(agent("a", project="app"), wide, deep) == "g-deep"
    assert where(agent("a", "/opt", project="app"), deep, wide) == "g-wide"


def test_project_name_and_alias(tmp_path: Path) -> None:
    ctx = make_context(tmp_path)
    projects = [{"name": "APP", "path": "/a", "aliases": ["Web-App", 7]}, "nonsense"]
    ctx.config = Config({"projects": projects})
    restore = records.use(ctx)
    try:
        rec = agent("a", project="App")
        assert rules.matches(rule("project", "app"), rec)
        assert rules.matches(rule("project", "Web-App"), rec)
        assert not rules.matches(rule("project", "tools"), rec)
        assert not rules.matches(rule("project", "web-app"), agent("b"))
        assert not rules.matches(rule("project", "app"), agent("c", project="web-app"))
        ctx.config = Config({"projects": "nonsense"})
        assert not rules.matches(rule("project", "Web-App"), rec)
    finally:
        restore()


def test_manual_beats_rules_beats_inherit() -> None:
    hand, ruled, told = group("g-hand"), group("g-rule", rule("cwd_prefix", "/srv")), group("g-in")
    groups, rec = (hand, ruled, told), agent("a")
    ref = "box1/claude-a"
    assert where(rec, *groups, assign={ref: manual("g-hand")}) == "g-hand"
    assert where(rec, *groups, assign={ref: manual("g-in", "inherit")}) == "g-rule"
    assert where(rec, hand, told, assign={ref: manual("g-in", "inherit")}) == "g-in"
    assert where(rec, hand, told, assign={ref: manual("g-in", "auto")}) == "g-in"
    assert where(rec, ruled, assign={ref: manual("g-removed")}) == "g-rule"


def test_archived_group_rules_ignored() -> None:
    old = group("g-old", rule("cwd_prefix", "/srv"), archived=True)
    assert where(agent("a"), old) is None
    assert where(agent("a"), old, assign={"box1/claude-a": manual("g-old")}) is None


def test_sibling_majority_never_self_or_unassigned() -> None:
    one, two = group("g-one"), group("g-two")
    others = (agent("b"), agent("c"), agent("d"), agent("e"))
    assign = {f"box1/claude-{k}": manual("g-one") for k in "bc"} | {
        "box1/claude-d": manual("g-two")
    }
    assert where(agent("a"), one, two, assign=assign, others=others) == "g-one"
    tie = {"box1/claude-b": manual("g-one"), "box1/claude-d": manual("g-two")}
    assert where(agent("a"), one, two, assign=tie, others=others) is None
    assert where(agent("a"), one, two, others=others) is None
    assert where(agent("a"), one, assign={"box1/claude-a": manual("g-x")}) is None
    # by repository, wherever the checkout is
    away = agent("f", "/opt/f", "box2", common="/srv/app/.git")
    mine = agent("a", "/srv/x", common="/srv/app/.git")
    assert where(mine, one, assign={"box2/claude-f": manual("g-one")}, others=(away,)) == "g-one"


@pytest.mark.parametrize("cwd", ["/tmp", "/", "/home/alice", "/root"])
def test_shared_directories_make_no_siblings(cwd: str) -> None:
    others = (agent("b", cwd),)
    assign = {"box1/claude-b": manual("g-one")}
    assert where(agent("a", cwd), group("g-one"), assign=assign, others=others) is None


def test_subagent_follows_parent() -> None:
    parent = agent("p")
    child = agent("p-sub-1", "/elsewhere", parent="claude-p")
    registry = Registry(
        groups=(group("g-one"), group("g-two")),
        assign={"box1/claude-p": manual("g-one"), "box1/claude-p-sub-1": manual("g-two")},
    )
    seen = {"box1/claude-p": parent, "box1/claude-p-sub-1": child}
    found = rules.effective(registry, child, seen)
    assert (found.group, found.source, found.why) == (
        "g-one",
        "manual",
        "subagent of box1/claude-p",
    )
    assert rules.effective(registry, child, {"box1/claude-p-sub-1": child}) is None
    circle = agent("x", parent="claude-x")
    assert rules.effective(registry, circle, {"box1/claude-x": circle}) is None


def test_plugin_rule_and_its_exception(tmp_path: Path) -> None:
    ctx = make_context(tmp_path)
    restore = records.use(ctx)

    def broken(rec: Agent, found: dict) -> bool:
        raise RuntimeError("no such thing")

    try:
        rules._failed.clear()
        rules.install([GroupRule("demo.model", lambda rec, r: rec.model == r["value"])])
        assert rules.types()[-1] == "demo.model"
        assert rules.matches(rule("demo.model", "small"), agent("a", model="small"))
        rules.install([GroupRule("demo.broken", broken)])
        assert not rules.matches(rule("demo.broken", "x"), agent("a"))
        assert not rules.matches(rule("demo.broken", "x"), agent("b"))
        assert not rules.matches(rule("demo.model", "small"), agent("a", model="small"))
        lines = next(ctx.paths.journal_dir.glob("*.jsonl")).read_text().splitlines()
        assert len(lines) == 1 and "group.rule_error" in lines[0]
    finally:
        rules.install([])
        restore()


def _annotate(monkeypatch: pytest.MonkeyPatch, registry: Registry, *found: Agent) -> Fleet:
    monkeypatch.setattr(hosts_fleet, "records", lambda **_: list(found))
    return rules.annotate(Fleet(tuple(card_of(r) for r in found), rev=1, epoch="e"), registry)


def test_annotate_sets_group_project_rows_hex_dormant(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = Registry(
        rev=3,
        stale=True,
        groups=(group("g-b", order=2), group("g-a", order=1), group("g-old", archived=True)),
        assign={"box1/claude-a": manual("g-a"), "box1/claude-d": manual("g-b")},
        projects=(Project("p-build", "build", "g-a", ("box1/claude-a",)),),
        projects_rev=4,
        layout={"g-a": LayoutEntry(1.0, 2.0)},
        layout_rev=5,
    )
    found = (
        agent("a"),
        agent("a-sub-1", parent="claude-a"),
        agent("d", "/opt", state="dead"),
        agent("z", "/var"),
    )
    fleet = _annotate(monkeypatch, registry, *found)
    assert [c.group_id for c in fleet.cards] == ["g-a", "g-a", "g-b", None]
    assert [c.project_id for c in fleet.cards] == ["p-build", None, None, None]
    first, second = fleet.groups
    assert (first.id, first.colour_hex, first.counts, first.dormant) == (
        "g-a",
        "#00afff",
        {"idle": 1},
        False,
    )
    assert (second.id, second.counts, second.dormant) == ("g-b", {"dead": 1}, True)
    assert fleet.groups_stale and fleet.projects == registry.projects
    assert (fleet.projects_rev, fleet.layout_rev, fleet.layout) == (4, 5, registry.layout)


def test_annotate_uses_the_stored_group_of_a_card_without_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = Registry(groups=(group("g-a"),), assign={"box1/claude-a": manual("g-a")})
    monkeypatch.setattr(hosts_fleet, "records", lambda **_: [])
    fleet = rules.annotate(Fleet((card_of(agent("a")),), rev=1, epoch="e"), registry)
    assert fleet.cards[0].group_id == "g-a"


def test_annotate_deterministic_and_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = Registry(groups=(group("g-a"),), assign={"box1/claude-a": manual("g-a")})
    found = [agent(k) for k in "abc"]
    one = _annotate(monkeypatch, registry, *found)
    two = _annotate(monkeypatch, registry, *reversed(found))
    assert {c.ref: c.group_id for c in one.cards} == {c.ref: c.group_id for c in two.cards}
    assert {c.group_id for c in one.cards} == {"g-a"}
    assert rules.annotate(one, registry) == one


def test_annotate_500_cards_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    groups = tuple(
        group(f"g-{n}", *(rule("cwd_prefix", f"/srv/{n}/{m}") for m in range(10)), order=n)
        for n in range(30)
    )
    found = [agent(str(n), f"/opt/{n % 7}") for n in range(500)]
    registry = Registry(groups=groups, assign={"box1/claude-0": manual("g-1")})
    started = time.monotonic()
    _annotate(monkeypatch, registry, *found)
    assert time.monotonic() - started < 0.5


def test_xterm_hex_table() -> None:
    table = {0: "#000000", 1: "#800000", 7: "#c0c0c0", 8: "#808080", 9: "#ff0000", 15: "#ffffff"}
    table |= {16: "#000000", 39: "#00afff", 208: "#ff8700", 231: "#ffffff", 232: "#080808"}
    table |= {255: "#eeeeee", 300: "#eeeeee", -1: "#000000"}
    assert {n: rules.xterm_hex(n) for n in table} == table
