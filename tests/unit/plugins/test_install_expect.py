"""`actl plugin add|update --expect NOTICE_ID`: what a look without a terminal showed, and only
that, is installed; the source may move between the look and the command."""

from __future__ import annotations

import io
import subprocess
import sys

import pytest
from tests.unit.plugins.test_install import Env, args, env, refused

from agentctl_core.kernel.errors import Refused
from agentctl_core.plugins import installcmd

__all__ = ["env"]  # the fixture


@pytest.fixture(autouse=True)
def no_terminal(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installcmd, "_trial", lambda paths: env.trial)
    monkeypatch.setattr(sys, "stdin", io.StringIO())


def look(env: Env, call, **how) -> Refused:
    """The answer without a terminal and without --yes: the notice, its id, the command."""
    return refused("confirm_required", call, args(env, yes=False, json=True, **how), io.StringIO())


def tag(env: Env, name: str, commit: str) -> None:
    bare = env.remote()
    subprocess.run(["git", f"--git-dir={bare}", "tag", "-f", name, commit], check=True)


def test_the_look_names_the_notice_and_the_command(env: Env) -> None:
    env.publish()
    source = f"file://{env.remote()}"
    seen = look(env, installcmd.cmd_add, source=source)
    notice_id = seen.extra["notice"]["notice_id"]
    command = f"actl plugin add {source} --yes --expect {notice_id}"
    assert (seen.extra["notice_id"], seen.extra["command"]) == (notice_id, command)
    assert command in seen.text


def test_a_branch_that_moved_since_the_look_installs_nothing(env: Env) -> None:
    env.publish()
    source = f"file://{env.remote()}"
    notice_id = look(env, installcmd.cmd_add, source=source).extra["notice_id"]
    moved = env.publish(version="0.2.0")
    before = env.snapshot()
    refused(
        "notice_changed",
        installcmd.cmd_add,
        args(env, source=source, expect=notice_id),
        io.StringIO(),
    )
    assert env.snapshot() == before and env.entry() is None
    again = look(env, installcmd.cmd_add, source=source).extra["notice_id"]
    assert installcmd.cmd_add(args(env, source=source, expect=again), io.StringIO()) == 0
    assert env.entry()["commit"] == moved


def test_a_moved_tag_installs_nothing(env: Env) -> None:
    first = env.publish()
    tag(env, "v1", first)
    source = f"file://{env.remote()}"
    notice_id = look(env, installcmd.cmd_add, source=source, ref="v1").extra["notice_id"]
    tag(env, "v1", env.publish(version="0.2.0"))
    how = {"source": source, "ref": "v1", "expect": notice_id}
    refused("notice_changed", installcmd.cmd_add, args(env, **how), io.StringIO())
    assert env.entry() is None


def test_the_right_id_installs_the_commit_that_was_shown(env: Env) -> None:
    first = env.publish()
    source = f"file://{env.remote()}"
    seen = look(env, installcmd.cmd_add, source=source, ref=first)
    assert f"--ref {first} --yes --expect" in seen.extra["command"]
    how = {"source": source, "ref": first, "expect": seen.extra["notice_id"]}
    assert installcmd.cmd_add(args(env, **how), io.StringIO()) == 0
    assert env.entry()["commit"] == first


def test_an_update_installs_only_the_notice_that_was_shown(env: Env) -> None:
    first = env.add()
    env.publish(version="0.2.0")
    seen = look(env, installcmd.cmd_update, ids=["demo"])
    assert "actl plugin update demo --yes --expect n-" in seen.extra["command"]
    third = env.publish(version="0.3.0")
    stale = args(env, ids=["demo"], expect=seen.extra["notice_id"])
    refused("notice_changed", installcmd.cmd_update, stale, io.StringIO())
    assert env.entry()["commit"] == first
    fresh = look(env, installcmd.cmd_update, ids=["demo"]).extra["notice_id"]
    assert installcmd.cmd_update(args(env, ids=["demo"], expect=fresh), io.StringIO()) == 0
    assert env.entry()["commit"] == third


def test_expect_names_one_plugin_and_an_update_that_is_there(env: Env) -> None:
    env.add("demo")
    env.add("other")
    many = args(env, ids=["demo", "other"], expect="n-0123456789abcdef")
    assert "exactly one" in refused("bad_request", installcmd.cmd_update, many, io.StringIO()).text
    gone = args(env, ids=["demo"], expect="n-0123456789abcdef")
    refused("notice_changed", installcmd.cmd_update, gone, io.StringIO())
