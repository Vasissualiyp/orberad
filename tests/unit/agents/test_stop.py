import pytest

from agentctl_core import agents
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor, Patch

PERSON = Actor("cli", human=True)
PARENT = Actor("mcp", agent="box1/claude-parent")


def refused(code: str, ref, actor=PERSON, **kwargs) -> None:
    with pytest.raises(Refused) as caught:
        agents.kill(ref, actor=actor, **kwargs)
    assert caught.value.code == code


def test_kill_closes_the_pane_and_marks_dead(env) -> None:
    rec = env.start()
    assert agents.kill(rec.key, actor=PERSON).state == "dead"
    assert env.tmux.killed == ["%0"]
    assert env.ctx.store.apply(rec.key, Patch("Stop", "done"), source="hook") is None
    assert agents.get(rec.key).state == "dead"
    refused("dead", rec.key)


def test_a_pane_that_is_gone_still_leaves_a_dead_record(env) -> None:
    rec = env.start()
    env.tmux.live.clear()
    assert agents.kill(rec, actor=PERSON).state == "dead"
    assert env.tmux.killed == []


def test_a_pane_id_reused_by_a_new_server_is_not_killed(env) -> None:
    rec = env.start()
    env.tmux.live.clear()
    env.tmux.windows.clear()
    env.tmux.server_pid += 1
    other = env.start()
    assert agents.kill(rec.key, actor=PERSON).state == "dead"
    assert env.tmux.killed == []
    assert other.tmux.pane_id in env.tmux.live


def test_the_spawning_agent_may_kill_and_no_other(env) -> None:
    rec = env.start(actor=PARENT)
    refused("inside_agent", rec.key, Actor("mcp", agent="box1/claude-other"))
    assert env.tmux.killed == []
    assert agents.kill(rec.key, actor=PARENT).state == "dead"


def test_stale_and_subagent_are_refused(env) -> None:
    rec = env.start()
    refused("stale", rec.key, expect_since="2000-01-01T00:00:00+00:00")
    env.ctx.store.set_fields(rec.key, {"parent": "memory-x"}, source="test")
    refused("subagent", rec.key)
    assert env.tmux.killed == []
