"""Help of the two commands other programs run: it describes them and starts no server."""

from __future__ import annotations

import io
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.auth.contrib import Auth
from agentctl_core.cli import main
from agentctl_core.cli.contrib import COMMANDS, Commands
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.contrib import CliCommand
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.mcp import server
from agentctl_core.mcp.contrib import Mcp
from agentctl_core.testing.agents import FakeTmux, make_context


class Extra:
    """The command before `cli.contrib` lists it."""

    id = "test.node"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api) -> None:
        if "node" not in dict(COMMANDS):
            command = CliCommand("node", "the node", "agentctl_core.cli.node:Command")
            api.points.contribute("core.cli", command)


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator:
    ctx = make_context(tmp_path, tmux=FakeTmux())
    restore = records.use(ctx)
    booted = boot(
        [CorePoints(), Harnesses(), Auth(), Commands(), Mcp(), Extra()],
        paths=ctx.paths,
        config=ctx.config,
    )
    stdin = io.StringIO()
    stdin.close()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(server, "main", lambda *a: pytest.fail("a server was started"))

    def call(*argv: str) -> SimpleNamespace:
        out, err = io.StringIO(), io.StringIO()
        status = main.run(list(argv), booted, out, err)
        return SimpleNamespace(status=status, out=out.getvalue(), err=err.getvalue())

    yield call
    restore()


def test_node_help_lists_ops(run, capsys) -> None:
    done = run("node", "--help")
    text = " ".join(done.out.split())
    assert done.status == 0 and "see docs/hosts.md" in text
    assert "info" in text and "dump" in text and "sweep" in text
    assert run("node", "call", "--help").status == 0
    assert "dump" in capsys.readouterr().out


def test_node_without_call_explains_itself(run) -> None:
    done = run("node")
    assert done.status == 2 and "Not for people" in done.out


def test_mcp_help_starts_no_server(run) -> None:
    done = run("mcp", "--help")
    assert done.status == 0 and "mcp" in done.out
