"""The backend contract, run against the backend over every machine: once with agents of this
machine, and once with agents of another one, reached through a stand-in ssh. Real tmux, the fake
agent, and on the other machine the node archive."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.auth.contrib import Auth
from agentctl_core.hosts import fleet, setup
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.clock import SystemClock
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.journal import Journal, Tailer
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.records import RecordStore
from agentctl_core.model.types import Agent, StartSpec
from agentctl_core.testing import backend_contract as contract
from agentctl_core.testing import fakessh
from agentctl_core.testing.tmux import wait_for
from agentctl_core.web import tail
from agentctl_core.web.contrib import WebCore
from agentctl_core.web.fleetbackend import FleetBackend
from agentctl_core.web.settingsfile import SettingsFile

# What the contract needs of Claude Code to resume it: the hooks of one finished turn, then a
# terminal that stays open.
STAND_IN = """
import json, subprocess, sys, time

args = sys.argv[1:]
with open(args[args.index("--settings") + 1]) as handle:
    hooks = json.load(handle)["hooks"]
resumed = args[args.index("--resume") + 1] if "--resume" in args else None
payload = {"session_id": resumed or "stand-in-session"}
for event in ("SessionStart", "Stop"):
    command = hooks[event][0]["hooks"][0]["command"]
    data = json.dumps({**payload, "hook_event_name": event})
    subprocess.run(command, shell=True, input=data, text=True, check=True, timeout=20)
while True:
    time.sleep(3600)
"""


def with_settings(backend: FleetBackend) -> FleetBackend:
    """The settings file the start gives the backend once it is over."""
    ctx = records.context()
    booted = boot([CorePoints(), Auth(), WebCore()], paths=ctx.paths, config=ctx.config)
    backend.settings_file = SettingsFile(ctx.paths, ctx.config, booted.points)
    return backend


class TestFleetBackendLocal(contract.BackendContract):
    settings_sample = ("web", "web.threads", 8)
    config = ""  # more of this machine's config

    @pytest.fixture(autouse=True)
    def world(self, real_tmux_bin, tmp_path, monkeypatch):
        monkeypatch.setattr(records, "_current", None)  # built from this test's environment
        self.claude = tmp_path / "claude-stand-in"
        self.claude.write_text(f"#!{sys.executable}\n{STAND_IN}")
        self.claude.chmod(0o700)
        config = tmp_path / "actl" / "config" / "config.toml"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(f'[harness.claude]\ncommand = ["{self.claude}"]\n{self.config}')
        ctx = records.context()
        assert ctx.config.get("harness.claude.command") == [str(self.claude)]  # never a real one
        self.cwd = str(tmp_path)
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True, timeout=10)
        first = ["-c", "user.name=alice", "-c", "user.email=alice@example.com", "commit"]
        first += ["-q", "--allow-empty", "-m", "first"]  # a worktree needs a commit to start from
        subprocess.run(["git", "-C", str(self.repo), *first], check=True, timeout=10)
        self.bus = Bus()
        self.tailer = Tailer(ctx.paths.journal_dir, start="end")
        yield
        self.bus.close()
        ctx.tmux().kill_server()

    def make_backend(self):
        return with_settings(FleetBackend(self.bus))

    def start_cwd(self):
        return self.cwd

    def repo_cwd(self):
        return str(self.repo)

    def subagent(self, backend):
        owner = agents.get(self.started(backend).ref)
        rec = Agent(key=f"{owner.kind}-sub1", host=owner.host, kind=owner.kind, parent=owner.key)
        records.context().store.create(rec)
        return backend.agent(rec.key).card

    def settle(self, backend):
        def quiet():
            return all(
                r.session_id and r.state in ("idle", "done", "dead") for r in agents.list_agents()
            )

        wait_for(quiet)

    def pump(self, backend):
        tail.pump(self.tailer, self.bus)
        self.bus.drain()


class SessionsOfBox2(FleetBackend):
    """`sessions` without a host lists this machine's; the contract's agents are on box2."""

    def sessions(self, *, host=None, **wanted):
        return super().sessions(host=host or "box2", **wanted)


class TestFleetBackendRemote(TestFleetBackendLocal):
    config = '[[hosts]]\nname = "box2"\n'

    @pytest.fixture(autouse=True)
    def box2(self, world, tmux_server, tmp_path, monkeypatch):
        self.home = tmp_path / "home2"
        remote_config = self.home / "actl" / "config"
        remote_config.mkdir(parents=True)
        (remote_config / "config.toml").write_text(
            f"[tmux]\nsocket = {json.dumps(str(tmux_server.socket))}\n"
            "[harness.fake]\nwork_s = 0.05\n"
            f"[harness.claude]\ncommand = [{json.dumps(str(self.claude))}]\n"
        )
        fakessh.install(tmp_path, monkeypatch, {"box2": self.home})
        fleet.forget()
        setup.run(setup.plan("box2", work=tmp_path), yes=True)

    def make_backend(self):
        return with_settings(SessionsOfBox2(self.bus))

    def start_cwd(self):
        return "~"

    def repo_cwd(self):
        return str(self.repo)

    def started(self, backend, prompt="hello", kind=None):
        spec = StartSpec(kind or self.kind, "~", contract.PERSON, prompt=prompt, host="box2")
        card = backend.start(spec)
        self.settle(backend)
        assert card.host == "box2"
        return card

    def settle(self, backend):
        def quiet():
            return all(
                r.session_id and r.state in ("idle", "done", "dead")
                for r in fleet.records(max_age=0)
                if not r.parent
            )

        wait_for(quiet, timeout=30)

    def answered(self, backend):
        # the change before made box2's data old; it is asked anew, and a slow answer comes after
        # the first fleet() that waits for it, with a new rev
        wait_for(lambda: not any(row.stale for row in backend.fleet().hosts), timeout=30)

    def subagent(self, backend):
        owner = self.started(backend)
        paths = Paths.from_env({"ACTL_HOME": str(Path(self.home) / "actl")})
        clock = SystemClock()
        journal = Journal(paths.journal_dir, clock=clock)
        store = RecordStore(paths, host="box2", journal=journal, clock=clock)
        rec = Agent(key=f"{owner.kind}-sub1", host="box2", kind=owner.kind, parent=owner.key)
        store.create(rec)
        fleet.touch("box2")
        return backend.agent(f"box2/{rec.key}").card
