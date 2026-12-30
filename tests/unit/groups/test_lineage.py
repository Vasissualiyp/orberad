"""What deleting, handing off and duplicating do to groups and projects."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.groups import hub, lineage, store
from agentctl_core.hosts import node, route, setup
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor, Agent, DeleteResult, DuplicateSpec, HandoffSpec
from agentctl_core.testing import fakessh
from agentctl_core.testing.agents import make_context

PERSON = Actor("web", human=True, via="click")
ONE, TWO, THREE = "box1/claude-one", "box1/claude-two", "box1/claude-three"


def _world(tmp_path: Path, config: str):
    directory = tmp_path / "actl" / "config"
    directory.mkdir(parents=True)
    (directory / "config.toml").write_text(config)
    ctx = make_context(tmp_path)
    restore = records.use(ctx)
    for name in ("one", "two", "three"):
        ctx.store.create(Agent(f"claude-{name}", "box1", "claude", cwd=f"/srv/{name}"))
    return ctx, restore


@pytest.fixture
def ctx(tmp_path: Path):
    ctx, restore = _world(tmp_path, "")
    yield ctx
    restore()


def grouped(*members: str, apply=hub.apply) -> None:
    apply("new", PERSON, None, name="lab")
    apply("set", PERSON, None, ids=list(members), group="g-lab")
    args = {"action": "new", "name": "crew", "group": "g-lab", "members": list(members)}
    apply("project", PERSON, None, master=members[0], **args)


def test_forget_after_delete_on_the_hub(ctx):
    grouped(ONE, TWO)
    ctx.store.remove("claude-one")
    lineage.forget([ONE])
    reg = hub.view()
    assert set(reg.assign) == {TWO}
    [project] = reg.projects
    assert project.members == (TWO,) and project.master is None
    lineage.forget([])
    assert hub.view() == reg


def test_forget_takes_many_at_once(ctx, monkeypatch):
    sent = []
    monkeypatch.setattr(
        hub, "apply_after", lambda op, actor, args, look_up: sent.append(args) or hub.view()
    )
    lineage.forget([f"box1/claude-{n}" for n in range(450)])
    assert [len(args["ids"]) for args in sent] == [200, 200, 50]


def test_forget_when_hub_down_logs_only(tmp_path, monkeypatch, caplog):
    ctx, restore = _world(tmp_path, '[[hosts]]\nname = "box2"\n[fleet]\nhub = "box2"\n')
    calls = []

    def down(host, op, payload, timeout=20.0):
        calls.append(op)
        raise Refused("host_down", "box2 does not answer", host=host, status="timeout")

    monkeypatch.setattr(node, "call", down)
    try:
        ctx.store.remove("claude-one")
        with caplog.at_level(logging.DEBUG, logger="actl"):
            lineage.forget([ONE])
        assert hub.pending() == 1  # the move is kept although the agent is gone
        assert calls == ["groups.apply"]  # no project change waits for a hub that is away
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    finally:
        restore()


def test_forget_reaches_a_hub_over_ssh(tmp_path, monkeypatch):
    home = tmp_path / "home2"
    (home / "actl" / "config").mkdir(parents=True)
    (home / "actl" / "config" / "config.toml").write_text('[fleet]\nhub = "box2"\n')
    ctx, restore = _world(tmp_path, '[[hosts]]\nname = "box2"\n[fleet]\nhub = "box2"\n')
    fakessh.install(tmp_path, monkeypatch, {"box2": home})
    try:
        setup.run(setup.plan("box2", work=tmp_path), yes=True)  # the hub runs the node archive
        grouped(ONE, TWO)
        assert set(hub.view().assign) == {ONE, TWO}
        ctx.store.remove("claude-one")
        lineage.forget([ONE])
        reg = hub.view()
        assert not reg.stale and set(reg.assign) == {TWO}
        assert [p.members for p in reg.projects] == [(TWO,)]
    finally:
        restore()


def test_follow_copies_stored_group_and_project(ctx):
    grouped(ONE, TWO)
    lineage.follow(THREE, ONE)
    reg = hub.view()
    given = reg.assign[THREE]
    assert (given.group, given.source, given.why) == ("g-lab", "inherit", "handoff")
    assert reg.projects[0].members == (ONE, TWO, THREE)


def test_follow_without_stored_group_changes_nothing(ctx):
    hub.apply("new", PERSON, None, name="lab", rules=[{"type": "cwd_prefix", "value": "/srv"}])
    before = hub.view()
    lineage.follow(THREE, ONE)
    assert hub.view() == before


def test_follow_with_a_group_that_cannot_be_written_only_logs(ctx, monkeypatch):
    grouped(ONE, TWO)

    def broken(*args, **kwargs):
        raise OSError("no space left")

    monkeypatch.setattr(store, "apply_local", broken)
    lineage.follow(THREE, ONE)
    lineage.forget([ONE])
    monkeypatch.setattr(hub, "view", broken)
    lineage.follow(THREE, ONE)
    lineage.forget([ONE])


def test_delete_forgets_the_returned_ref(ctx, monkeypatch):
    grouped(ONE, TWO)
    seen = []

    def delete(ref, *, actor, expect_since=None):
        seen.append((ref, actor, expect_since))
        return ONE

    monkeypatch.setattr(route, "delete", delete)
    assert lineage.delete("claude-one", actor=PERSON, expect_since="s") == ONE
    assert seen == [("claude-one", PERSON, "s")]
    assert set(hub.view().assign) == {TWO}


def test_delete_dead_forgets_only_deleted(ctx, monkeypatch):
    grouped(ONE, TWO)
    results = (DeleteResult(ONE, True, deleted=True), DeleteResult(TWO, False, code="alive"))
    monkeypatch.setattr(route, "delete_dead", lambda refs, **k: results, raising=False)
    assert lineage.delete_dead([ONE, TWO], actor=PERSON, dry_run=True) == results
    assert set(hub.view().assign) == {ONE, TWO}
    assert lineage.delete_dead([ONE, TWO], actor=PERSON) == results
    assert set(hub.view().assign) == {TWO}


@pytest.mark.parametrize("name", ["handoff", "duplicate"])
def test_handoff_and_duplicate_follow_the_source(ctx, monkeypatch, name):
    grouped(ONE, TWO)
    spec = HandoffSpec() if name == "handoff" else DuplicateSpec()
    seen = []

    def made(ref, given, *, actor):
        seen.append((ref, given, actor))
        return ctx.store.get("claude-three")

    monkeypatch.setattr(route, name, made)
    assert getattr(lineage, name)("claude-one", spec, actor=PERSON).key == "claude-three"
    assert seen == [(ONE, spec, PERSON)]
    assert hub.view().assign[THREE].group == "g-lab"


def test_a_refused_handoff_changes_nothing(ctx, monkeypatch):
    grouped(ONE, TWO)
    before = hub.view()

    def refuse(*args, **kwargs):
        raise Refused("busy", "not now")

    monkeypatch.setattr(route, "handoff", refuse)
    with pytest.raises(Refused):
        lineage.handoff(ONE, HandoffSpec(), actor=PERSON)
    assert hub.view() == before


def test_a_hanging_hub_costs_one_time_out_and_deleted_refs_are_never_looked_up(
    tmp_path, monkeypatch
):
    config = '[[hosts]]\nname = "box2"\n[[hosts]]\nname = "box3"\n[fleet]\nhub = "box2"\n'
    clock = FakeClock()
    (tmp_path / "actl" / "config").mkdir(parents=True)
    (tmp_path / "actl" / "config" / "config.toml").write_text(config)
    ctx = make_context(tmp_path, clock=clock)
    restore = records.use(ctx)
    ctx.store.create(Agent("claude-one", "box1", "claude", cwd="/srv/one"))
    calls = []

    def hangs(host, op, payload, timeout=20.0):
        calls.append((host, op))
        raise Refused("host_down", f"{host} does not answer", host=host, status="timeout")

    monkeypatch.setattr(node, "call", hangs)
    try:
        hub.apply("set", PERSON, None, ids=[ONE], auto=True)  # a move kept from before
        clock.advance(hub.RETRY_AFTER_FAIL_S + 1)
        calls.clear()
        lineage.forget([f"box3/claude-{n}" for n in range(450)])
        assert calls == [("box2", "groups.apply")]  # the replay: then it is known to be away
        assert hub.pending() == 4
        lineage.follow(ONE, "box1/claude-gone")
        lineage.forget(["box3/claude-more"])
        assert len(calls) == 1
    finally:
        restore()
