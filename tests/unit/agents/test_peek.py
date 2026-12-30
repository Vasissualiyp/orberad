import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.kernel.errors import NotFound, TmuxError
from agentctl_core.model.types import Actor

PERSON = Actor("cli", human=True)


def test_peek_reads_the_pane(env) -> None:
    rec = env.start()
    env.tmux.screen = "hello"
    viewer = Actor("web", role="viewer")
    assert agents.peek(rec.key, actor=viewer, lines=10, ansi=True).text == "hello"
    assert env.tmux.captures == [{"pane_id": "%0", "lines": 10, "ansi": True}]


@pytest.mark.parametrize(("asked", "got"), [(0, 1), (-3, 1), (10**9, 5000)])
def test_the_number_of_lines_is_bounded(env, asked, got) -> None:
    agents.peek(env.start(), actor=PERSON, lines=asked)
    assert env.tmux.captures[0]["lines"] == got


def test_a_pane_that_is_gone(env) -> None:
    rec = env.start()
    env.tmux.live.clear()
    with pytest.raises(NotFound, match="pane is gone"):
        agents.peek(rec.key, actor=PERSON)


def test_a_pane_that_closes_during_the_capture(env, monkeypatch) -> None:
    rec = env.start()

    def vanish(*args, **kwargs):
        env.tmux.live.clear()
        raise TmuxError("can't find pane")

    monkeypatch.setattr(env.tmux, "capture", vanish)
    with pytest.raises(NotFound, match="pane is gone"):
        agents.peek(rec.key, actor=PERSON)


def test_another_tmux_error_is_passed_on(env, monkeypatch) -> None:
    rec = env.start()

    def broken(*args, **kwargs):
        raise TmuxError("boom")

    monkeypatch.setattr(env.tmux, "capture", broken)
    with pytest.raises(TmuxError, match="boom"):
        agents.peek(rec.key, actor=PERSON)


def test_the_socket_of_the_record_is_used(env, tmp_path) -> None:
    rec = env.start()
    assert records.server_of(rec) is env.tmux
    env.tmux.socket = tmp_path / "moved.sock"
    other = records.server_of(rec)
    assert other is not env.tmux and str(other.socket) == rec.tmux.socket
