"""`actl group`: every operation by name, on the hub and away from it."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import groups
from agentctl_core.agents import rails, records
from agentctl_core.auth.contrib import Auth
from agentctl_core.cli import group, main
from agentctl_core.cli.contrib import COMMANDS, Commands
from agentctl_core.groups import hub
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.hosts import fleet, node
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.contrib import CliCommand
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import Ambiguous
from agentctl_core.model.types import Actor, Agent, Project, Registry
from agentctl_core.testing import fakessh
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

PERSON = Actor("cli", human=True)
ONE, TWO = "box1/memory-one", "box1/memory-two"
AWAY = """\
[fleet]
hub = "box2"
[[hosts]]
name = "box2"
node = ["python3", "-P", "-m", "agentctl_core"]
"""


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Extra:
    """The command before `cli.contrib` lists it."""

    id = "test.group"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api) -> None:
        if "group" not in dict(COMMANDS):
            command = CliCommand("group", "groups", "agentctl_core.cli.group:Command")
            api.points.contribute("core.cli", command)


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator:
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    fleet.forget()
    restores = []

    def build(config: str = "") -> SimpleNamespace:
        (tmp_path / "actl" / "config").mkdir(parents=True)
        (tmp_path / "actl" / "config" / "config.toml").write_text(config)
        ctx = make_context(tmp_path, tmux=FakeTmux())
        restores.extend([records.use(ctx), install_harness(InMemoryHarness())])
        for ident in ("one", "two"):
            rec = Agent(key=f"memory-{ident}", host="box1", kind="memory", cwd="/srv/app")
            ctx.store.create(rec)
        booted = boot(
            [CorePoints(), Harnesses(), Auth(), Commands(), Extra()],
            paths=ctx.paths,
            config=ctx.config,
        )

        def run(*argv: str, stdin: str | None = None) -> SimpleNamespace:
            out, err = io.StringIO(), io.StringIO()
            monkeypatch.setattr(sys, "stderr", err)
            if stdin is not None:
                monkeypatch.setattr(sys, "stdin", Terminal(stdin))
            status = main.run(["group", *argv], booted, out, err)
            return SimpleNamespace(status=status, out=out.getvalue(), err=err.getvalue())

        return SimpleNamespace(ctx=ctx, run=run, tmp=tmp_path)

    yield build
    fleet.forget()
    for restore in reversed(restores):
        restore()


@pytest.fixture
def env(make) -> SimpleNamespace:
    """This machine is the hub: two groups, a project of one agent."""
    built = make()
    groups.apply("new", PERSON, None, name="Lab Work")
    groups.apply("new", PERSON, None, name="Other")
    groups.apply("project", PERSON, None, action="new", name="demo", group="g-other", members=[ONE])
    return built


def g(reg: Registry, gid: str):
    return next(x for x in reg.groups if x.id == gid)


def p(reg: Registry) -> Project:
    (project,) = reg.projects
    return project


RULE = {"type": "cwd_prefix", "host": "box1", "value": "/srv/app"}
OPS = [
    (
        ["new", "Third", "--colour", "7", "--description", "d"],
        lambda r: g(r, "g-third").colour == 7,
    ),
    (["set", "lab work", "memory-one", TWO], lambda r: r.assign[TWO].group == "g-lab-work"),
    (["set", "lab work", ONE, "--remember"], lambda r: g(r, "g-lab-work").rules),
    (["set", "--auto", "memory-one"], lambda r: ONE not in r.assign),
    (
        ["rename", "other", "New Name", "--colour", "3"],
        lambda r: g(r, "g-other").name == "New Name",
    ),
    (["merge", "other", "lab work"], lambda r: p(r).group == "g-lab-work"),
    (["rm", "Other", "--yes"], lambda r: not r.projects and len(r.groups) == 1),
    (
        ["rule", "other", "add", "cwd_prefix", "/srv/app", "--host", "box1"],
        lambda r: g(r, "g-other").rules == (RULE,),
    ),
    (["order", "other", "-3"], lambda r: r.groups[0].id == "g-other"),
    (["reorder", "Other", "Lab Work"], lambda r: r.groups[0].id == "g-other"),
    (
        ["describe", "other", "--description", "text", "--keywords", "a, b,"],
        lambda r: (g(r, "g-other").description, g(r, "g-other").keywords) == ("text", ("a", "b")),
    ),
    (
        ["project", "new", "two", "-", "memory-two", "--master", "memory-two"],
        lambda r: (r.projects[1].group, r.projects[1].master) == ("__none", TWO),
    ),
    (["project", "rename", "demo", "dm", "--colour", "9"], lambda r: p(r).colour == 9),
    (["project", "rename", "demo", "dm", "--colour", "inherit"], lambda r: p(r).colour is None),
    (["project", "add", "Demo", "memory-two"], lambda r: p(r).members == (ONE, TWO)),
    (["project", "remove", "p-demo", ONE], lambda r: not r.projects),
    (["project", "rm", "demo"], lambda r: not r.projects),
    (["project", "collapse", "demo"], lambda r: p(r).collapsed),
    (["project", "collapse", "demo", "--open"], lambda r: not p(r).collapsed),
    (["project", "master", "demo", "memory-one"], lambda r: p(r).master == ONE),
    (["project", "master", "demo", "-"], lambda r: p(r).master is None),
    (["project", "move", "demo", "lab work"], lambda r: p(r).group == "g-lab-work"),
    (["project", "move", "demo", "-"], lambda r: p(r).group == "__none"),
]


@pytest.mark.parametrize(("argv", "holds"), OPS, ids=[" ".join(a[:3]) for a, _ in OPS])
def test_every_op_by_name(env, argv, holds) -> None:
    done = env.run(*argv)
    assert done.status == 0, done.err
    assert done.out == f"ok: {argv[0]} (rev {groups.view().rev})\n"
    assert holds(groups.view())


def test_op_json_is_the_registry(env) -> None:
    answer = json.loads(env.run("new", "Third", "--json").out)
    assert "g-third" in [x["id"] for x in answer["registry"]["groups"]]


def test_a_member_whose_record_is_gone_is_removed_as_it_stands(env, monkeypatch) -> None:
    calls = []

    def apply(op, actor, expect_rev, **args):
        calls.append(args)
        return groups.view()

    env.ctx.store.remove("memory-one")
    monkeypatch.setattr(groups, "apply", apply)
    assert env.run("project", "remove", "demo", ONE).status == 0
    assert calls == [{"action": "remove", "project": "p-demo", "members": [ONE]}]
    assert env.run("project", "remove", "demo", "memory-gone").status == 4


def test_names_fold_case_and_spaces(env) -> None:
    reg = groups.view()
    assert group.group_id(reg, "  LAB\t work ") == "g-lab-work"
    assert group.group_id(reg, "g-other") == "g-other"
    assert group.group_id(reg, "-") == "__none"
    assert group.project_id(reg, "DEMO") == "p-demo"
    done = env.run("set", "nothing", "memory-one")
    assert done.status == 4 and "no group 'nothing'" in done.err


def test_two_projects_of_one_name_are_ambiguous(env) -> None:
    groups.apply("project", PERSON, None, action="new", name="Demo", group="__none", members=[TWO])
    reg = groups.view()
    with pytest.raises(Ambiguous) as caught:
        group.project_id(reg, "demo")
    assert caught.value.candidates == ("p-demo", "p-demo-2")
    done = env.run("project", "rm", "demo")
    assert done.status == 4 and "p-demo, p-demo-2" in done.err and len(groups.view().projects) == 2


def test_usage_errors_change_nothing(env) -> None:
    before = groups.view().rev
    assert env.run("set", "other").status == 2
    assert env.run("set", "--auto", "--remember", ONE).status == 2
    assert env.run("rename", "other", "x", "--colour", "red").status == 2
    assert env.run("set", "-", ONE).status == 4
    assert env.run("new", "lab work").status == 2
    assert env.run().status == 2
    assert groups.view().rev == before


def test_rm_asks_and_refuses_without_terminal(env) -> None:
    refused = env.run("rm", "other")
    assert refused.status == 2 and "use --yes" in refused.err
    no = env.run("rm", "other", stdin="\n")
    assert no.status == 1 and "Remove group Other? Its agents become ungrouped." in no.err
    assert len(groups.view().groups) == 2
    assert env.run("rm", "other", stdin="y\n").status == 0
    assert [x.id for x in groups.view().groups] == ["g-lab-work"]


def test_ls_and_show_json_shapes(env) -> None:
    env.run("set", "other", "memory-one")
    env.run("rule", "other", "add", "cwd_prefix", "/srv/nowhere")
    env.run("project", "master", "demo", "memory-one")
    listed = json.loads(env.run("ls", "--json").out)
    assert set(listed) == {"groups", "projects", "ungrouped", "stale"}
    assert not listed["stale"] and [x["id"] for x in listed["projects"]] == ["p-demo"]
    shown = json.loads(env.run("show", "other", "--json").out)
    assert set(shown) == {"group", "cards", "projects"}
    assert shown["group"]["id"] == "g-other" and ONE in [c["ref"] for c in shown["cards"]]
    text = env.run("ls").out.splitlines()
    assert text[0].split() == ["NAME", "ID", "AGENTS", "PROJECTS"]
    assert text[1].split()[-3:] == ["g-lab-work", "0", "0"] and text[-1].startswith("ungrouped: ")
    out = env.run("show", "Other").out
    assert out.startswith("Other (g-other)\n") and "  cwd_prefix /srv/nowhere\n" in out
    assert f"  demo (p-demo), master {ONE}\n    {ONE}\n" in out
    assert "agents: none" in env.run("show", "lab work").out
    assert env.run("show", "-").status == 4


def test_dead_members_are_shown_but_not_counted(env) -> None:
    env.run("set", "other", "memory-one")
    for key in ("memory-one", "memory-two"):
        env.ctx.store.set_state(key, "dead", source="test", event="end")
    other = env.run("ls").out.splitlines()[2].split()
    assert other == ["Other", "g-other", "0", "1"]
    assert env.run("ls").out.splitlines()[-1] == "ungrouped: 0"
    cards = json.loads(env.run("show", "other", "--json").out)["cards"]
    # the second agent is beside the first one, so it is in that group too
    assert {c["ref"] for c in cards} == {ONE, TWO}


def test_sync_on_the_hub_has_nothing_to_send(env) -> None:
    assert env.run("sync").out == "this machine holds the groups\n"
    assert json.loads(env.run("sync", "--json").out) == {"sent": 0}


def test_set_while_hub_down_is_queued_and_sync_sends_it(make, monkeypatch) -> None:
    env = make(AWAY)
    home = env.tmp / "box2"
    home.mkdir()
    fakessh.install(env.tmp, monkeypatch, {"box2": home})
    up = fakessh.os.environ[fakessh.MAP_ENV]
    assert env.run("new", "lab").status == 0

    monkeypatch.setenv(fakessh.MAP_ENV, "{}")
    queued = env.run("set", "lab", "memory-one")
    assert queued.status == 0, queued.err
    assert queued.out == (
        "queued: the hub does not answer; the move is sent when it is back (actl group sync)\n"
    )
    refused = env.run("new", "more")
    assert refused.status == 3 and "other changes must wait" in refused.err
    still = env.run("sync")
    assert still.status == 3 and "1 still kept: box2 does not answer" in still.err
    hub._mark(fetched_at=0)  # the copy is older than it may be used unasked
    assert "(a copy from box2, which does not answer)" in env.run("ls").out
    assert "old copy" in env.run("show", "nothing").err

    monkeypatch.setenv(fakessh.MAP_ENV, up)
    assert env.run("sync").out == "sent 1 kept moves\n"
    there = node.call("box2", "groups.view", {})["registry"]
    assert there["assign"][ONE]["group"] == "g-lab"
    assert env.run("sync").out == "sent 0 kept moves\n"
