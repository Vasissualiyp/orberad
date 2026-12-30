"""`actl sweep`: a dry run unless --yes, and an agent only its own workers."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import rails, records
from agentctl_core.auth.contrib import Auth
from agentctl_core.cli import main
from agentctl_core.cli.contrib import COMMANDS, Commands
from agentctl_core.groups import lineage
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.hosts import fleet, sweep
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.contrib import CliCommand
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.model.types import Agent
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

ITEMS = (
    sweep.SweepItem("box1/memory-a", "one\x1b[2J", "2026-01-01T00:00:00Z", True),
    sweep.SweepItem("box2/memory-b", "", "2026-01-02T00:00:00Z", False, "kept", "alive"),
)


class Extra:
    """The command before `cli.contrib` lists it."""

    id = "test.sweep"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api) -> None:
        if "sweep" not in dict(COMMANDS):
            command = CliCommand("sweep", "sweep", "agentctl_core.cli.sweep:Command")
            api.points.contribute("core.cli", command)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    ctx = make_context(tmp_path, tmux=FakeTmux())
    restores = [records.use(ctx), install_harness(InMemoryHarness())]
    fleet.forget()
    booted = boot(
        [CorePoints(), Harnesses(), Auth(), Commands(), Extra()], paths=ctx.paths, config=ctx.config
    )

    def run(*argv: str) -> SimpleNamespace:
        out, err = io.StringIO(), io.StringIO()
        monkeypatch.setattr(sys, "stderr", err)
        status = main.run(["sweep", *argv], booted, out, err)
        return SimpleNamespace(status=status, out=out.getvalue(), err=err.getvalue())

    yield SimpleNamespace(ctx=ctx, run=run)
    fleet.forget()
    for restore in reversed(restores):
        restore()


@pytest.fixture
def swept(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    calls: list[dict] = []
    forgotten: list[list[str]] = []

    def fake(**kwargs):
        calls.append(kwargs)
        return sweep.SweepResult(kwargs["dry_run"], ITEMS, {"box3": "down"})

    monkeypatch.setattr(sweep, "sweep", fake)
    monkeypatch.setattr(lineage, "forget", lambda refs: forgotten.append(list(refs)))
    return SimpleNamespace(calls=calls, forgotten=forgotten)


def test_dry_run_by_default(env, swept) -> None:
    done = env.run()
    assert done.status == 0, done.err
    (call,) = swept.calls
    assert call["dry_run"] and call["limit"] == sweep.LIMIT_DEFAULT
    assert call["hosts"] is None and call["only_spawned_by"] is None and call["actor"].human
    assert done.out.splitlines() == [
        "box1/memory-a  one  2026-01-01T00:00:00Z",
        "box2/memory-b    2026-01-02T00:00:00Z  alive",
        "skipped: box3 (down)",
        "nothing deleted: run again with --yes to delete these",
    ]
    assert not swept.forgotten
    assert json.loads(env.run("--json").out)["dry_run"] is True


def test_yes_deletes_and_forgets(env, swept) -> None:
    done = env.run("--yes", "--limit", "5", "--host", "box1", "--host", "box2")
    assert done.status == 0, done.err
    (call,) = swept.calls
    assert not call["dry_run"] and call["limit"] == 5 and call["hosts"] == ["box1", "box2"]
    assert swept.forgotten == [["box1/memory-a"]]
    assert done.out.splitlines()[-1] == "deleted 1"


def test_inside_an_agent_only_own_workers(env, swept, monkeypatch) -> None:
    monkeypatch.setenv("ACTL_AGENT", "memory-lead")
    env.run("--yes")
    (call,) = swept.calls
    assert call["only_spawned_by"] == "box1/memory-lead" and not call["dry_run"]
    assert not call["actor"].human


def test_unknown_agent_never_deletes(env, swept, monkeypatch) -> None:
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: True)
    done = env.run("--yes")
    (call,) = swept.calls
    assert call["dry_run"] and call["only_spawned_by"] == rails.UNKNOWN
    assert "can only list" in done.out and not swept.forgotten


def test_the_real_sweep_deletes_only_with_yes(env) -> None:
    old = "2026-01-01T00:00:00Z"
    env.ctx.store.create(
        Agent(key="memory-gone", host="box1", kind="memory", state="dead", state_since=old)
    )
    assert "box1/memory-gone" in env.run().out
    assert env.ctx.store.get("memory-gone") is not None
    done = env.run("--yes")
    assert done.status == 0 and done.out.splitlines()[-1] == "deleted 1", done.out
    assert env.ctx.store.get("memory-gone") is None
    assert env.run().out == "deleted 0\n"
    assert env.run("--host", "box9").status == 4
