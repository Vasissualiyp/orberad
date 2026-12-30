"""The cap on starts by agents: three a minute per calling agent, shared by every process."""

from __future__ import annotations

import multiprocessing
from pathlib import Path

import pytest

from agentctl_core.agents import records, startcap
from agentctl_core.kernel.errors import RateLimited, Refused
from agentctl_core.model.types import Actor
from agentctl_core.testing.agents import make_context

PERSON = Actor("cli", human=True)
PARENT = Actor("mcp", agent="box1/claude-parent")


def test_a_person_is_never_limited(env) -> None:
    for _ in range(startcap.LIMIT * 3):
        env.start(PERSON)


def test_an_agent_starts_three_a_minute_and_refusals_do_not_count(env) -> None:
    with pytest.raises(Refused):
        env.start(PARENT, cwd="/nonexistent/place")  # refused before it is counted
    for _ in range(startcap.LIMIT):
        env.start(PARENT)
    env.clock.advance(20)
    with pytest.raises(RateLimited) as caught:
        env.start(PARENT)
    assert caught.value.retry_after == 40 and len(env.ctx.store.all()) == startcap.LIMIT
    env.start(Actor("cli", agent="box1/claude-other"))  # another agent has its own count
    env.start(Actor("web", agent="unknown"))  # an agent that cannot say who it is is one agent
    env.clock.advance(41)
    env.start(PARENT)


def test_the_command_line_and_the_mcp_server_share_the_count(env, monkeypatch) -> None:
    from agentctl_core.agents import rails
    from agentctl_core.mcp import identity

    parent = env.start(PERSON)
    monkeypatch.setenv("ACTL_AGENT", parent.key)  # both run inside that agent
    by_cli, by_mcp = rails.cli_actor(), identity.caller().actor
    assert by_cli.agent == by_mcp.agent == f"box1/{parent.key}"
    env.start(by_cli)
    env.start(by_mcp)
    env.start(Actor("node", agent=by_cli.agent, via="box2"))  # sent by another machine
    with pytest.raises(RateLimited):
        env.start(by_cli)


def test_a_damaged_count_file_is_forgotten(env) -> None:
    path = env.ctx.paths.state_dir / startcap.FILE
    for text in ('{"starts": {"box1/claude-parent": 5}}', '{"starts": [1]}', "nonsense"):
        path.write_text(text)
        startcap.take(PARENT)


def _take_three(home: str, out: multiprocessing.Queue) -> None:
    restore = records.use(make_context(Path(home)))
    taken = 0
    for _ in range(startcap.LIMIT):
        try:
            startcap.take(PARENT)
            taken += 1
        except RateLimited:
            pass
    restore()
    out.put(taken)


def test_two_processes_share_one_count(tmp_path: Path) -> None:
    spawn = multiprocessing.get_context("spawn")
    out = spawn.Queue()
    processes = [spawn.Process(target=_take_three, args=(str(tmp_path), out)) for _ in range(2)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(30)
    assert sorted(out.get(timeout=5) for _ in processes) in ([0, 3], [1, 2])
