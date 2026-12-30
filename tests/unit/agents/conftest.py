from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

PERSON = Actor("cli", human=True)


@pytest.fixture
def env(tmp_path: Path):
    tmux = FakeTmux()
    clock = FakeClock()
    harness = InMemoryHarness()
    ctx = make_context(tmp_path, tmux=tmux, clock=clock)
    restore_ctx = records.use(ctx)
    restore_harness = install_harness(harness)
    project = tmp_path / "demo-project"
    project.mkdir()

    def start(actor: Actor = PERSON, **fields):
        fields = {"kind": "memory", "cwd": str(project), **fields}
        return agents.start(StartSpec(actor=actor, **fields))

    def journal():
        lines = []
        for path in sorted(ctx.paths.journal_dir.glob("*.jsonl")):
            lines += path.read_text().splitlines()
        return lines

    yield SimpleNamespace(
        ctx=ctx,
        tmux=tmux,
        clock=clock,
        harness=harness,
        project=project,
        start=start,
        journal=journal,
    )
    restore_harness()
    restore_ctx()
