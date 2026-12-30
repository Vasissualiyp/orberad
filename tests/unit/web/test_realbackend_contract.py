"""The backend contract, run against the real backend with the fake agent in a real tmux."""

import subprocess
import sys

import pytest

from orberad import agents
from orberad.agents import records
from orberad.auth.contrib import Auth
from orberad.kernel.boot import boot
from orberad.kernel.bus import Bus
from orberad.kernel.corepoints import CorePoints
from orberad.kernel.journal import Tailer
from orberad.model.types import Agent
from orberad.testing import backend_contract as contract
from orberad.testing.tmux import wait_for
from orberad.web import tail
from orberad.web.contrib import WebCore
from orberad.web.realbackend import AgentsBackend
from orberad.web.settingsfile import SettingsFile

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


class TestRealBackend(contract.BackendContract):
    planned = frozenset(
        {
            "group_op",
            "groups",
        }
    )
    settings_sample = ("web", "web.threads", 8)

    @pytest.fixture(autouse=True)
    def world(self, real_tmux_bin, tmp_path, monkeypatch):
        monkeypatch.setattr(records, "_current", None)  # built from this test's environment
        claude = tmp_path / "claude-stand-in"
        claude.write_text(f"#!{sys.executable}\n{STAND_IN}")
        claude.chmod(0o700)
        config = tmp_path / "orberad" / "config" / "config.toml"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(f'[harness.claude]\ncommand = ["{claude}"]\n')
        ctx = records.context()
        assert ctx.config.get("harness.claude.command") == [str(claude)]  # never a real Claude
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
        backend = AgentsBackend(self.bus)
        ctx = records.context()
        booted = boot([CorePoints(), Auth(), WebCore()], paths=ctx.paths, config=ctx.config)
        backend.settings_file = SettingsFile(ctx.paths, ctx.config, booted.points)
        return backend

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
