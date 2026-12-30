"""The registry file on the hub: writing, replayed moves and forgetting dead agents."""

from __future__ import annotations

import json
import multiprocessing
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.groups import store
from agentctl_core.hosts import route
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, Agent, Card, Fleet, HostRow
from agentctl_core.testing.agents import make_context

PERSON = Actor("web", human=True, via="click")
ONE, TWO, AWAY = "box1/claude-one", "box1/claude-two", "box2/claude-away"
DAY = 24 * 3600.0


def _find(ref: str) -> Agent:
    host, _, key = ref.partition("/")
    if not key.startswith("claude-"):
        raise NotFound(f"no agent {ref!r}")
    return Agent(key, host, "claude", cwd="/srv/app")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = FakeClock()
    ctx = make_context(tmp_path, clock=clock)
    restore = records.use(ctx)
    monkeypatch.setattr(store, "finder", lambda known=None: _find)

    def apply(op: str, at: str | None = None, idem: str | None = None, **args: object):
        return store.apply_local(op, PERSON, None, args, at=at, idem=idem)

    def journal(name: str) -> list[dict]:
        lines = []
        for path in sorted(ctx.paths.journal_dir.glob("*.jsonl")):
            lines += [json.loads(line) for line in path.read_text().splitlines()]
        return [line["data"] for line in lines if line["name"] == name]

    file = ctx.paths.state_dir / store.FILE
    yield SimpleNamespace(ctx=ctx, clock=clock, apply=apply, journal=journal, file=file)
    restore()


def _group(env: SimpleNamespace, name: str) -> str:
    return next(g.id for g in env.apply("new", name=name).groups if g.name == name)


def _project(env: SimpleNamespace, name: str, group: str, *members: str) -> str:
    made = env.apply("project", action="new", name=name, group=group, members=list(members))
    return next(p.id for p in made.projects if p.name == name)


def _fleet(*hosts: str, **states: str) -> Fleet:
    cards = tuple(
        Card(ref, ref.split("/")[0], ref.split("/")[1], "x", "claude", state, state, "")
        for ref, state in ((r.replace("_", "/claude-"), s) for r, s in states.items())
    )
    rows = tuple(HostRow(name) for name in hosts)
    return Fleet(cards, rev=1, epoch="e", hosts=rows)


def test_empty_file_gives_empty_registry(env) -> None:
    registry = store.view_local()
    assert (registry.rev, registry.groups, registry.assign, registry.projects) == (0, (), {}, ())
    assert not env.file.exists()


def test_apply_persists_and_revisions_survive_reload(env) -> None:
    gid = _group(env, "app")
    env.apply("set", ids=[ONE], group=gid)
    pid = _project(env, "build", gid, ONE)
    registry = store.view_local()
    assert (registry.rev, registry.projects_rev, registry.layout_rev) == (2, 1, 0)
    assert registry.assign[ONE].group == gid and registry.projects[0].id == pid
    data = json.loads(env.file.read_text())
    assert data["registry_rev"] == 2 and data["v"] == 1
    assert env.journal("group.changed")[-1] == {
        "op": "project",
        "rev": 2,
        "projects_rev": 1,
        "layout_rev": 0,
    }


def test_idem_applies_once(env) -> None:
    gid = _group(env, "app")
    env.apply("set", ids=[ONE], group=gid, idem="a" * 32)
    env.apply("set", ids=[ONE], auto=True)
    registry = env.apply("set", ids=[ONE], group=gid, idem="a" * 32)
    assert ONE not in registry.assign and registry.rev == 3


def test_applied_ids_are_bounded(env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "APPLIED_MAX", 2)
    for number in range(4):
        env.apply("new", name=f"g{number}", idem=f"{number:032x}")
    assert json.loads(env.file.read_text())["applied"] == [f"{2:032x}", f"{3:032x}"]


def test_set_into_merged_group_follows_and_into_removed_is_not_found(env) -> None:
    gid = _group(env, "app")
    data = json.loads(env.file.read_text())
    data["gone"] = {"g-old": gid, "g-dropped": None}
    env.file.write_text(json.dumps(data))
    assert env.apply("set", ids=[ONE], group="g-old").assign[ONE].group == gid
    with pytest.raises(NotFound, match="removed"):
        env.apply("set", ids=[TWO], group="g-dropped")
    assert TWO not in store.view_local().assign
    assert store.view_local().gone == {"g-old": gid, "g-dropped": None}


def test_replayed_older_set_loses_and_conflict_journaled(env) -> None:
    first, second = _group(env, "one"), _group(env, "two")
    old = iso(env.clock.now())
    env.clock.advance(60)
    env.apply("set", ids=[ONE], group=second)
    registry = env.apply("set", at=old, ids=[ONE], group=first)
    assert registry.assign[ONE].group == second
    assert env.journal("group.conflict") == [{"ids": [ONE], "at": old}]


def test_bad_entries_skipped_and_journaled(env) -> None:
    _group(env, "app")
    data = json.loads(env.file.read_text())
    data["groups"]["g-bad"] = {"id": "g-bad"}
    data["groups"]["g-app"]["later"] = "kept"
    data["extra"] = 1
    env.file.write_text(json.dumps(data))
    assert [g.id for g in store.view_local().groups] == ["g-app"]
    assert env.journal("group.bad_entry") == [{"entries": ["groups/g-bad"], "count": 1}]
    env.apply("new", name="other")
    data = json.loads(env.file.read_text())
    assert data["groups"]["g-bad"] == {"id": "g-bad"}  # not thrown away by a write
    assert data["groups"]["g-app"]["later"] == "kept" and data["extra"] == 1


def test_gc_forgets_after_14_days_only_for_answered_hosts(env) -> None:
    gid = _group(env, "app")
    env.apply("set", ids=[ONE, TWO, AWAY], group=gid)
    _project(env, "build", gid, ONE, TWO, AWAY)
    assert not store.gc(_fleet("box1", box1_one="idle", box1_two="idle"), now=env.clock.now())
    env.clock.advance(13 * DAY)
    assert not store.gc(_fleet("box1", box1_one="idle"), now=env.clock.now())
    env.clock.advance(2 * DAY)
    rows = (HostRow("box1", up=False), HostRow("box2", stale=True))
    down = Fleet((), rev=1, epoch="e", hosts=rows)
    assert not store.gc(down, now=env.clock.now())
    assert store.gc(_fleet("box1", box1_one="idle"), now=env.clock.now())
    registry = store.view_local()
    assert sorted(registry.assign) == [ONE, AWAY]
    assert registry.projects[0].members == (ONE, AWAY)
    assert (registry.rev, registry.projects_rev, registry.layout_rev) == (3, 2, 0)


def test_gc_counts_a_member_never_seen_from_its_first_absence(env) -> None:
    _project(env, "build", "__none", ONE)
    env.clock.advance(30 * DAY)
    assert not store.gc(_fleet("box1"), now=env.clock.now())
    env.clock.advance(15 * DAY)
    assert store.gc(_fleet("box1"), now=env.clock.now())
    registry = store.view_local()
    assert registry.projects == () and store.load().gone == {"p-build": None}


def test_gc_clears_dead_or_vanished_master_keeps_members(env) -> None:
    for name, master in (("dead", ONE), ("gone", TWO), ("away", AWAY)):
        made = env.apply(
            "project", action="new", name=name, group="__none", members=[master], master=master
        )
    assert [p.master for p in made.projects] == [ONE, TWO, AWAY]
    assert store.gc(_fleet("box1", box1_one="dead"), now=env.clock.now())
    projects = store.view_local().projects
    assert [p.master for p in projects] == [None, None, AWAY]
    assert [p.members for p in projects] == [(ONE,), (TWO,), (AWAY,)]


def test_gc_drops_projects_of_archived_and_layout_of_unknown_and_bumps_only_layout(env) -> None:
    gid = _group(env, "app")
    data = json.loads(env.file.read_text())
    place = {"x": 0.0, "y": 0.0}
    data["layout"] = {gid: place, "__none": place, "g-gone": place, "p-gone": place}
    env.file.write_text(json.dumps(data))
    assert store.gc(_fleet("box1"), now=env.clock.now())
    registry = store.view_local()
    assert sorted(registry.layout) == ["__none", gid]
    assert (registry.rev, registry.projects_rev, registry.layout_rev) == (1, 0, 1)
    pid = _project(env, "build", gid, ONE)
    data = json.loads(env.file.read_text())
    data["groups"][gid]["archived"] = True
    env.file.write_text(json.dumps(data))
    assert store.gc(_fleet("box1", box1_one="idle"), now=env.clock.now())
    assert store.view_local().projects == () and store.load().gone[pid] is None
    assert sorted(store.view_local().layout) == ["__none"]


def _write_many(prefix: str) -> None:
    for number in range(20):
        store.apply_local("new", PERSON, None, {"name": f"{prefix}{number}"})


def test_a_machine_that_does_not_answer_is_not_taken_for_the_hub(monkeypatch) -> None:
    waits = []

    def resolve(ref: str, *, wait: float) -> Agent:
        waits.append(wait)
        raise Refused("host_down", "box2 did not answer", host="box2", status="timeout")

    monkeypatch.setattr(route, "resolve", resolve)
    find = store.finder()
    for _ in range(2):
        with pytest.raises(NotFound, match="box2 did not answer"):
            find(AWAY)
    assert store.LOOKUP_S >= waits[0] > waits[1]  # one budget for the whole operation


def test_two_processes_writing_lose_nothing(env) -> None:
    fork = multiprocessing.get_context("fork")
    writers = [fork.Process(target=_write_many, args=(p,)) for p in ("a", "b")]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(60)
    assert [w.exitcode for w in writers] == [0, 0]
    registry = store.view_local()
    assert len(registry.groups) == 40 and registry.rev == 40
