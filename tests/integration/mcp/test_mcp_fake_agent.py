"""The whole chain: a fake agent in a real tmux pane calls tools of the MCP server injected into
it, which starts and ends a worker."""

import json
import time
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.model.types import Actor, Agent, StartSpec
from agentctl_core.testing.agents import make_context

PERSON = Actor("cli", human=True)


@pytest.fixture
def start(tmp_path: Path, real_tmux_bin: str):
    """Start a fake agent as a person; the tmux server is the program's own, killed by conftest."""
    restore = records.use(make_context(tmp_path))
    project = tmp_path / "app"
    project.mkdir()

    def make() -> Agent:
        return agents.start(StartSpec(kind="fake", cwd=str(project), actor=PERSON))

    yield make
    restore()


def _ask(rec: Agent, name: str, arguments: dict) -> str:
    """Have the agent call a tool; its reply."""
    ref = f"{rec.host}/{rec.key}"
    before = _replies(rec, name)
    agents.send(ref, f"/tool {name} {json.dumps(arguments)}", actor=PERSON)
    deadline = time.monotonic() + 30
    while len(found := _replies(rec, name)) == len(before):
        assert time.monotonic() < deadline, f"no reply to {name}"
        time.sleep(0.1)
    return found[-1]


def _replies(rec: Agent, name: str) -> list[str]:
    path = Path(rec.run_dir) / "fake.jsonl"
    lines = path.read_text().splitlines() if path.exists() else []
    head = f"tool {name}: "
    texts = (json.loads(line)["text"] for line in lines)
    return [t.removeprefix(head) for t in texts if t.startswith(head)]


def test_fake_agent_lists_fleet_through_injected_server(start) -> None:
    rec = start()
    listed = json.loads(_ask(rec, "fleet_list", {}))
    assert [a["ref"] for a in listed["agents"]] == [f"box1/{rec.key}"]


def test_fake_agent_spawns_and_kills_its_worker(start) -> None:
    rec, sibling = start(), start()
    spawned = json.loads(_ask(rec, "fleet_spawn", {"prompt": "hi", "kind": "fake"}))
    worker = spawned["ref"]
    assert agents.get(worker).spawned_by == f"box1/{rec.key}"
    killed = json.loads(_ask(rec, "fleet_kill", {"ref": worker}))
    assert killed == {"ref": worker, "state": "dead"}
    refused = json.loads(_ask(rec, "fleet_kill", {"ref": f"box1/{sibling.key}"}))
    assert refused["code"] == "inside_agent"
    assert agents.get(f"box1/{sibling.key}").state != "dead"
