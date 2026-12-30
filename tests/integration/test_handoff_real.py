"""A handoff whose source's tmux session is gone starts the new agent in a new session."""

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.model.types import Actor, HandoffSpec, StartSpec
from agentctl_core.testing.tmux import wait_for

PERSON = Actor("cli", human=True)


@pytest.fixture
def context(real_tmux_bin, monkeypatch):
    monkeypatch.setattr(records, "_current", None)  # built from this test's environment
    ctx = records.context()
    yield ctx
    ctx.tmux().kill_server()


def test_the_old_session_gone_means_a_new_one(context, tmp_path) -> None:
    def start(session):
        spec = StartSpec(kind="fake", cwd=str(tmp_path), actor=PERSON, tmux_session=session)
        rec = agents.start(spec)
        wait_for(lambda: agents.get(rec.key).session_id)  # its SessionStart hook arrived
        return rec

    old, keeper = start("work"), start("other")  # the other keeps the server up
    server = context.tmux()
    server.run("kill-session", "-t", "=work")
    gone = lambda: {r.key: r.state for r in agents.list_agents()}[old.key] == "dead"  # noqa: E731
    wait_for(gone)  # a watcher pass notices the pane went
    assert "work" not in server.run("list-sessions", "-F", "#{session_name}").split()
    new = agents.handoff(f"box1/{old.key}", HandoffSpec(), actor=PERSON)
    assert new.tmux.session == "work" and server.pane(new.tmux.pane_id) is not None
    sessions = server.run("list-sessions", "-F", "#{session_name}").split()
    assert sorted(sessions) == ["other", "work"]
    assert agents.get(old.key).handoff_to[-1]["ref"] == f"box1/{new.key}"
    assert agents.get(keeper.key).state != "dead"
