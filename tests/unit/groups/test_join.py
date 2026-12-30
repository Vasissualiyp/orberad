"""Starting an agent into a group and a project."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.groups import hub, join, rules, store
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, Agent, StartSpec
from agentctl_core.testing.agents import make_context

PERSON = Actor("web", human=True, via="click")
CALLER = "box1/claude-caller"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ctx = make_context(tmp_path)
    restore = records.use(ctx)
    extra: dict = {}
    started: list[StartSpec] = []

    def add(key: str, cwd: str = "/srv/app", **fields: object) -> str:
        ctx.store.create(Agent(key, "box1", "claude", cwd=cwd, **fields))
        return f"box1/{key}"

    def start(spec: StartSpec) -> Agent:
        started.append(spec)
        ref = add(f"claude-new{len(started)}", spec.cwd, extra=dict(extra))
        return ctx.store.get(ref.partition("/")[2])

    def find(ref: str) -> Agent:
        rec = ctx.store.get(ref.rpartition("/")[2])
        if rec is None:
            raise NotFound(f"no agent {ref!r}")
        return rec

    monkeypatch.setattr(join.route, "start", start)
    monkeypatch.setattr(store, "finder", lambda known=None: find)

    def run(actor: Actor = PERSON, cwd: str = "/opt/new", **fields: object):
        return join.start(StartSpec("claude", cwd, actor, **fields))

    def apply(op: str, **args: object):
        return hub.apply(op, PERSON, None, **args)

    def group(name: str, *members: str) -> str:
        gid = next(g.id for g in apply("new", name=name).groups if g.name == name)
        if members:
            apply("set", ids=list(members), group=gid)
        return gid

    def project(name: str, gid: str, *members: str) -> str:
        made = apply("project", action="new", name=name, group=gid, members=list(members))
        return next(p.id for p in made.projects if p.name == name and p.group == gid)

    yield SimpleNamespace(
        ctx=ctx,
        add=add,
        run=run,
        apply=apply,
        group=group,
        project=project,
        started=started,
        extra=extra,
    )
    restore()


def _agent(ref: str | None = CALLER) -> Actor:
    return Actor("mcp", human=False, agent=ref)


def _project(env: SimpleNamespace, pid: str):
    return next(p for p in hub.view().projects if p.id == pid)


def test_person_unknown_project_not_found_nothing_started(env) -> None:
    with pytest.raises(NotFound):
        env.run(join_project="nothing")
    assert env.started == []


def test_person_ambiguous_name_bad_request(env) -> None:
    one, two = env.add("claude-a"), env.add("claude-b")
    env.project("build", env.group("app"), one)
    env.project("build", env.group("site"), two)
    with pytest.raises(Refused) as caught:
        env.run(join_project="build")
    assert caught.value.code == "bad_request" and env.started == []


def test_unknown_group_not_found_nothing_started(env) -> None:
    with pytest.raises(NotFound):
        env.run(group="g-nothing")
    assert env.started == []


def test_unknown_p_id_not_found(env) -> None:
    env.add("claude-caller")
    with pytest.raises(NotFound):
        env.run(_agent(), join_project="p-nothing")
    assert env.started == []


def test_stale_view_never_refuses(env, monkeypatch: pytest.MonkeyPatch) -> None:
    real = hub.view
    monkeypatch.setattr(hub, "view", lambda: replace(real(), stale=True))
    result = env.run(join_project="nothing", group="g-nothing")
    assert len(env.started) == 1 and result.join_error["code"] == "not_found"


def test_the_spec_handed_on_names_no_group_and_no_project(env) -> None:
    pid = env.project("build", "__none", env.add("claude-a"))
    env.run(join_project=pid, group="__none")
    assert (env.started[0].join_project, env.started[0].group) == (None, None)


def test_explicit_group_manual(env) -> None:
    gid = env.group("app")
    result = env.run(group=gid)
    found = hub.view().assign["box1/claude-new1"]
    assert (found.group, found.source, found.why) == (gid, "manual", "chosen at start")
    assert (result.group, result.project, result.join_error) == (gid, None, None)


def test_agent_start_inherits_caller_group(env) -> None:
    gid = env.group("app", env.add("claude-caller"))
    result = env.run(_agent())
    found = hub.view().assign["box1/claude-new1"]
    assert (found.source, found.why, found.by) == ("inherit", f"started by {CALLER}", CALLER)
    assert result.group == gid and result.join_error is None


def test_agent_creates_project_with_caller_master_and_member(env) -> None:
    gid = env.group("app", env.add("claude-caller"))
    result = env.run(_agent(), join_project="build")
    made = _project(env, result.project)
    assert (made.name, made.group, made.master) == ("build", gid, CALLER)
    assert made.members == (CALLER, "box1/claude-new1") and result.group == gid


def test_second_start_joins(env) -> None:
    env.group("app", env.add("claude-caller"))
    first = env.run(_agent(), join_project="build")
    second = env.run(_agent(), join_project="  Build ")
    assert second.project == first.project and second.join_error is None
    assert len(_project(env, first.project).members) == 3


def test_without_group_uses_caller_group(env) -> None:
    gid = env.group("app", env.add("claude-caller"))
    pid = env.project("build", gid, env.add("claude-a"))
    other = env.project("build", "__none", env.add("claude-b"))
    result = env.run(_agent(), join_project="build")
    assert (result.project, result.group) == (pid, gid) and pid != other


def test_person_joins_a_project_and_its_group(env) -> None:
    gid = env.group("app")
    pid = env.project("build", gid, env.add("claude-a"))
    result = env.run(join_project=pid)
    assert (result.project, result.group, result.join_error) == (pid, gid, None)
    assert hub.view().assign["box1/claude-new1"].why == f"joined {pid} at start"


def test_caller_in_other_group_not_added(env) -> None:
    env.group("app", env.add("claude-caller"))
    other = env.group("site")
    result = env.run(_agent(), join_project="build", group=other)
    made = _project(env, result.project)
    assert made.members == ("box1/claude-new1",) and made.master is None
    assert result.group == other


def test_unknown_caller_creates_with_new_agent_only(env) -> None:
    result = env.run(_agent("unknown"), join_project="build")
    made = _project(env, result.project)
    assert made.members == ("box1/claude-new1",) and made.master is None


def test_caller_leaves_old_project(env) -> None:
    env.add("claude-caller")
    old = env.project("old", "__none", CALLER)
    result = env.run(_agent(), join_project="build")
    assert CALLER in _project(env, result.project).members
    assert old not in [p.id for p in hub.view().projects]


def test_no_group_anywhere_creates_in_ungrouped(env) -> None:
    env.add("claude-caller")
    result = env.run(_agent(), join_project="build")
    made = _project(env, result.project)
    assert (made.group, made.master, result.group) == ("__none", CALLER, None)


@pytest.mark.parametrize("kind", ["project", "group"])
def test_concurrent_create_falls_back_to_add(env, monkeypatch, kind: str) -> None:
    real = hub.apply

    def racing(op: str, actor: Actor, expect_rev: int | None, **args: object):
        if op == "new" or args.get("action") == "new":  # another start gets there first
            other = {**args, "members": ["box1/claude-a"]} if kind == "project" else args
            other.pop("master", None)
            real(op, actor, expect_rev, **other)
            raise Refused("bad_request", "taken")
        return real(op, actor, expect_rev, **args)

    env.add("claude-a")
    monkeypatch.setattr(hub, "apply", racing)
    if kind == "project":
        result = env.run(_agent("unknown"), join_project="build")
        assert result.join_error is None
        assert _project(env, result.project).members == ("box1/claude-a", "box1/claude-new1")
    else:
        env.extra["git_common"] = "/srv/tools/.git"
        result = env.run(cwd="/srv/tools")
        assert result.group == "g-tools" and result.join_error is None


def test_a_create_refused_for_another_reason_is_reported(env, monkeypatch) -> None:
    real = hub.apply

    def refusing(op: str, actor: Actor, expect_rev: int | None, **args: object):
        if args.get("action") == "new":
            raise Refused("bad_request", "too many projects")
        return real(op, actor, expect_rev, **args)

    monkeypatch.setattr(hub, "apply", refusing)
    result = env.run(_agent("unknown"), join_project="build")
    assert result.join_error == {"code": "bad_request", "text": "too many projects"}


def test_failure_after_start_is_reported_not_raised(env, monkeypatch) -> None:
    gid = env.group("app")
    pid = env.project("build", gid, env.add("claude-a"))
    real = hub.apply

    def down(op: str, actor: Actor, expect_rev: int | None, **args: object):
        if op == "project":
            raise Refused("host_down", "box2 does not answer")
        return real(op, actor, expect_rev, **args)

    monkeypatch.setattr(hub, "apply", down)
    result = env.run(join_project=pid, group=gid)
    assert result.join_error == {"code": "host_down", "text": "box2 does not answer"}
    assert (result.group, result.project) == (gid, None) and len(env.started) == 1


def test_repository_group_joined_by_name(env) -> None:
    gid = env.group("Tools")
    env.extra["git_common"] = "/srv/tools/.git"
    result = env.run(cwd="/srv/tools-wt-x")
    found = hub.view().assign["box1/claude-new1"]
    assert (found.group, found.source, found.why) == (gid, "auto", "same repository name")
    assert result.group == gid and result.join_error is None


def test_repository_group_made_with_its_rule(env) -> None:
    env.extra["git_common"] = "/srv/tools/.git"
    result = env.run(cwd="/srv/tools")
    (made,) = hub.view().groups
    assert made.name == "tools" and result.group == made.id
    assert [(r["type"], r["value"], r["host"]) for r in made.rules] == [
        ("git_common", "/srv/tools/.git", "*")
    ]


@pytest.mark.parametrize(
    "common",
    [None, "/home/alice/.git", "/tmp/.git", "/.git", "/srv/bare.git"],
)
def test_no_repository_group_for(env, common: str | None) -> None:
    if common:
        env.extra["git_common"] = common
    result = env.run(cwd="/opt/x")
    assert hub.view().groups == () and result.group is None and result.join_error is None


def test_repository_groups_can_be_switched_off(env) -> None:
    env.ctx.paths.config_dir.mkdir(parents=True, exist_ok=True)
    env.ctx.paths.config_file.write_text("[groups]\nauto = false\n")
    restore = records.use(make_context(env.ctx.paths.home.parent))
    try:
        env.extra["git_common"] = "/srv/tools/.git"
        assert env.run(cwd="/srv/tools").group is None and hub.view().groups == ()
    finally:
        restore()


def test_no_repository_group_over_a_rule(env) -> None:
    gid = next(
        g.id
        for g in env.apply(
            "new", name="app", rules=[{"type": "cwd_prefix", "value": "/srv", "host": "*"}]
        ).groups
    )
    env.extra["git_common"] = "/srv/tools/.git"
    assert env.run(cwd="/srv/tools").group == gid
    assert len(hub.view().groups) == 1 and rules.types()[0] == "git_common"


def test_a_name_is_compared_as_it_is_stored(env) -> None:
    first = env.run(_agent("unknown"), join_project="the   build")
    second = env.run(join_project="The Build")
    assert second.project == first.project and first.join_error is None
    assert _project(env, first.project).name == "the build"


def test_the_caller_goes_along_to_the_start(env) -> None:
    env.run(_agent(), group=env.group("app"))
    (spec,) = env.started
    assert spec.actor == _agent() and (spec.group, spec.join_project) == (None, None)
