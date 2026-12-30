"""Person channels: a booted core with one sample plugin, an owner's device and a fake fleet."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import agents, builtin
from agentctl_core.agents import rails, records
from agentctl_core.agents.shown import digest
from agentctl_core.auth.channels import pairing_for
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.types import Identity
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.contrib import PersonChannel
from agentctl_core.kernel.journal import Journal
from agentctl_core.model.types import Actor, Option, Permission, StartSpec
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

CHANNEL = "sample-chat.owner"
SUBJECT = "chat-alice"
OPTIONS = (Option(1, "Yes"), Option(2, "Yes, always"), Option(3, "No"))


def permission(**fields) -> Permission:
    base = {"text": "Bash: ls", "options": OPTIONS, "id": "h1", "whole": True}
    return Permission(**base | fields)


class Plugin:
    """A sample plugin with a chat; its Api is kept for the test."""

    def __init__(self, owner: str = "sample-chat") -> None:
        self.id = self.owner = owner
        self.api = None

    def register(self, api) -> None:
        self.api = api
        channel = PersonChannel(f"{self.owner}.owner", "Sample chat")
        api.points.contribute("core.person_channels", channel)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """`world.boot(answer_from=[...])` gives the running thing; most tests use `chat`."""
    monkeypatch.setenv("ACTL_HOME", str(tmp_path / "actl"))
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    undo = []

    def start(answer_from=(CHANNEL,), surface="cli", extra=()):
        clock, tmux, harness = FakeClock(), FakeTmux(), InMemoryHarness()
        listed = ", ".join(f'"{name}"' for name in answer_from)
        home = tmp_path / "actl"
        make_context(tmp_path, tmux=tmux, clock=clock)  # makes the directories
        (home / "config").mkdir(parents=True, exist_ok=True)
        paths = make_context(tmp_path, tmux=tmux, clock=clock).paths
        paths.config_file.write_text(f"[agents]\nanswer_from = [{listed}]\n")
        ctx = make_context(tmp_path, tmux=tmux, clock=clock)
        undo.append(records.use(ctx))
        undo.append(install_harness(harness))
        config = configuration.load(ctx.paths)
        plugin, other = Plugin(), Plugin("other-chat")
        found = builtin.contributors(
            config=config, env={"ACTL_HOME": str(home)}, extra=[plugin, other, *extra]
        )
        booted = boot(found, paths=ctx.paths, config=config, clock=clock, surface=surface)
        journal = Journal(ctx.paths.journal_dir, clock=clock)
        sessions = SessionStore(ctx.paths, config=config, clock=clock, journal=journal)
        identity = Identity("pair", "pair:laptop")
        _, owner = sessions.issue(identity, name="laptop", role="owner", method="pair")
        project = tmp_path / "demo-project"
        project.mkdir(exist_ok=True)
        w = SimpleNamespace(
            ctx=ctx, clock=clock, tmux=tmux, harness=harness, booted=booted, plugin=plugin,
            other=other, sessions=sessions, owner=owner, paths=ctx.paths, config=config,
        )  # fmt: skip

        def code(by=owner.id, name="", channel=CHANNEL):
            return pairing_for(ctx.paths, channel, clock).create(by=by, name=name).code

        def agent(asked=None, **fields):
            spec = StartSpec(actor=Actor("cli", human=True), kind="memory", cwd=str(project))
            rec = agents.start(spec)
            clock.advance(1)
            fields.setdefault("permission", asked or permission())
            return ctx.store.set_state(
                rec.key, "needs_permission", source="hook", event="t", fields=fields
            )

        def link(answers=True, subject=SUBJECT):
            made = code() if answers else w.handle.code().code
            return w.handle.redeem(made, subject, "my chat")

        def answer(device, rec, **more):
            given = {"shown": digest(rec), "expect_since": rec.state_since}
            given |= {"choice": "1", "label": "Yes", "subject": SUBJECT} | more
            subject = given.pop("subject")
            return w.handle.answer(device.id, subject, f"box1/{rec.key}", **given)

        def journal_of(name):
            lines = []
            for path in sorted(ctx.paths.journal_dir.glob("*.jsonl")):
                lines += path.read_text().splitlines()
            return [line for line in lines if f'"{name}"' in line]

        def audit():
            path = ctx.paths.auth_dir / "audit.jsonl"
            return path.read_text().splitlines() if path.exists() else []

        w.code, w.agent, w.link, w.answer = code, agent, link, answer
        w.journal_of, w.audit = journal_of, audit
        w.handle = plugin.api.person_channel(CHANNEL)
        return w

    yield SimpleNamespace(boot=start)
    for restore in reversed(undo):
        restore()


@pytest.fixture
def chat(world):
    return world.boot()
