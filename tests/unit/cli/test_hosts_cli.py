"""`actl hosts`: the list, `check` and `setup`, with a fake ssh and a real node."""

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
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.hosts import fleet, node
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.contrib import CliCommand
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import Refused
from agentctl_core.testing import fakessh
from agentctl_core.testing.agents import FakeTmux, make_context

NODE = 'node = ["python3", "-P", "-m", "agentctl_core"]'
CONFIG = f"""\
[[hosts]]
name = "box2"
{NODE}
[[hosts]]
name = "box3"
{NODE}
[[hosts]]
name = "box4"
"""


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Extra:
    """The command before `cli.contrib` lists it."""

    id = "test.hosts"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api) -> None:
        if "hosts" not in dict(COMMANDS):
            command = CliCommand("hosts", "machines", "agentctl_core.cli.hosts:Command")
            api.points.contribute("core.cli", command)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    (tmp_path / "actl" / "config").mkdir(parents=True)
    (tmp_path / "actl" / "config" / "config.toml").write_text(CONFIG)
    ctx = make_context(tmp_path, tmux=FakeTmux())
    restore = records.use(ctx)
    fleet.forget()
    homes = {name: tmp_path / name for name in ("box2", "box4")}
    for home in homes.values():
        home.mkdir()
    fakessh.install(tmp_path, monkeypatch, homes)  # box3 does not resolve
    log = tmp_path / "ssh.log"
    monkeypatch.setenv(fakessh.LOG_ENV, str(log))
    booted = boot(
        [CorePoints(), Harnesses(), Auth(), Commands(), Extra()], paths=ctx.paths, config=ctx.config
    )

    def run(*argv: str, stdin: str | None = None) -> SimpleNamespace:
        out, err = io.StringIO(), io.StringIO()
        monkeypatch.setattr(sys, "stderr", err)
        if stdin is not None:
            monkeypatch.setattr(sys, "stdin", Terminal(stdin))
        status = main.run(list(argv), booted, out, err)
        return SimpleNamespace(status=status, out=out.getvalue(), err=err.getvalue())

    yield SimpleNamespace(run=run, homes=homes, log=log)
    fleet.forget()
    restore()


def fake_nodes(monkeypatch) -> None:
    def call(host, op, payload, timeout=20.0):
        if host == "box3":
            text = "box3 cannot be reached: ssh: no\x1b[2J\nroute"
            raise Refused("host_down", text, status="unreachable")
        return {"records": []}

    monkeypatch.setattr(node, "call", call)


def test_hosts_ls_json(env, monkeypatch) -> None:
    fake_nodes(monkeypatch)
    done = env.run("hosts", "--json")
    assert done.status == 0, done.err
    rows = json.loads(done.out)["hosts"]
    assert [(r["name"], r["x"]["status"]) for r in rows] == [
        ("box1", "local"),
        ("box2", "ok"),
        ("box3", "unreachable"),
        ("box4", "ok"),
    ]


def test_hosts_text_has_columns_and_the_error_under_a_down_machine(env, monkeypatch) -> None:
    fake_nodes(monkeypatch)
    for argv in (["hosts"], ["hosts", "ls"], ["hosts", "--fresh"], ["hosts", "ls", "--fresh"]):
        lines = env.run(*argv).out.splitlines()
        assert lines[0].split() == ["HOST", "STATUS", "AGE", "AGENTS", "VERSION"]
        assert lines[3].split()[:2] == ["box3", "unreachable"]
        assert lines[4] == "    box3 cannot be reached: ssh: no route"
        assert len(lines) == 6


def test_fresh_before_ls_is_kept(env, monkeypatch) -> None:
    fake_nodes(monkeypatch)
    seen = []
    real = fleet.snapshot

    def snapshot(**kwargs):
        seen.append(kwargs["max_age"])
        return real(**kwargs)

    monkeypatch.setattr(fleet, "snapshot", snapshot)
    env.run("hosts", "--fresh", "ls")
    env.run("hosts", "ls")
    assert seen == [0.0, None]


def test_check_ok_and_down_exit_codes(env) -> None:
    good = env.run("hosts", "check", "box2")
    assert good.status == 0, good.err
    assert good.out.startswith("box2: ok, actl ") and "protocol 1, tmux " in good.out
    answer = json.loads(env.run("hosts", "check", "box2", "--json").out)
    assert answer["host"] == "box2" and answer["ok"] and answer["info"]["protocol"] == 1

    down = env.run("hosts", "check", "box3")
    assert down.status == 3 and not down.out
    assert "status: unreachable" in down.err and "Could not resolve hostname box3" in down.err
    error = json.loads(env.run("hosts", "check", "box3", "--json").err)
    assert (error["code"], error["status"]) == ("host_down", "unreachable")

    own = env.run("hosts", "check", "box1")
    assert own.status == 2 and "this is this machine" in own.err
    assert env.run("hosts", "check", "box9").status == 4


def test_check_tries_a_machine_that_is_backed_off(env, monkeypatch) -> None:
    fleet.failed("box2", Refused("host_down", "gone", status="unreachable"))
    assert fleet.down("box2") is not None
    assert env.run("hosts", "check", "box2").status == 0
    assert fleet.down("box2") is None


def test_setup_shows_commands_and_needs_yes_without_terminal(env) -> None:
    done = env.run("hosts", "setup", "box4")
    assert done.status == 2 and "use --yes" in done.err and not done.out
    assert "This installs the node program on box4 (" in done.err
    assert "  ssh box4 -- sh -c " in done.err and "node call info" in done.err
    no = env.run("hosts", "setup", "box4", stdin="n\n")
    assert no.status == 1 and "Go on with box4? [y/N]" in no.err and "not installed" in no.err
    assert not env.log.exists()  # nothing was sent
    assert env.run("hosts", "setup", "box9").status == 4
    assert env.run("hosts", "setup", "box1", "--yes").status == 3


def test_setup_with_yes_installs(env) -> None:
    done = env.run("hosts", "setup", "box4", "--yes")
    assert done.status == 0, done.err
    assert (
        done.out.startswith("box4: node ") and "installed at .local/share/actl/node.pyz" in done.out
    )
    assert (env.homes["box4"] / ".local/share/actl/node.pyz").is_file()
    answer = json.loads(env.run("hosts", "setup", "box4", "--json", stdin="y\n").out)
    assert answer["host"] == "box4" and answer["version"] and answer["python"]


def test_check_prints_one_line_whatever_the_node_says(env, monkeypatch) -> None:
    info = {"version": "1\nbox9: ok\x1b[2J", "python": "3", "protocol": 1, "tmux": False}
    monkeypatch.setattr(node, "call", lambda host, op, payload, timeout=20.0: info)
    done = env.run("hosts", "check", "box2")
    assert done.out == "box2: ok, actl 1 box9: ok, Python 3, protocol 1, tmux no\n"


def test_check_reports_a_machine_that_calls_itself_by_another_name(env, monkeypatch) -> None:
    monkeypatch.setattr(node, "call", lambda host, op, payload, timeout=20.0: {"host": "other"})
    done = env.run("hosts", "check", "box2")
    assert done.status == 3 and "box2 calls itself 'other'" in done.err
