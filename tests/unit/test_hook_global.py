import io
import os

import pytest

from agentctl_core import hook
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.records import RecordStore
from agentctl_core.model.types import Agent, Patch, TmuxLoc
from agentctl_core.testing.agents import InMemoryHarness, install_harness

KEY = "memory-tmux77-1"


@pytest.fixture
def store():
    paths = Paths.from_env()
    paths.ensure()
    store = RecordStore(paths, host="box1")
    loc = TmuxLoc("/tmp/x.sock", 77, "%1")
    store.create(Agent(key=KEY, host="box1", kind="memory", state="working", tmux=loc))
    restore = install_harness(InMemoryHarness(script={"Stop": Patch("Stop", "done")}))
    yield store
    restore()


def run(*, argv=("memory", "Stop", "--global"), **env) -> int:
    env = {**os.environ, "TMUX": "/tmp/x.sock,77,0", "TMUX_PANE": "%1", **env}
    return hook.main(list(argv), io.StringIO('{"a": 1}'), env)


def test_the_record_of_the_pane_is_updated(store) -> None:
    assert run() == 0
    assert store.get(KEY).state == "done"


@pytest.mark.parametrize(
    "env",
    [
        {"TMUX_PANE": "%2"},
        {"TMUX": "/tmp/other.sock,77,0"},
        {"TMUX": "/tmp/x.sock,78,0"},
        {"TMUX_PANE": ""},
        {"ACTL_AGENT": KEY},
    ],
)
def test_no_match_is_silent_and_creates_nothing(store, env, capsys) -> None:
    assert run(**env) == 0
    assert [(r.key, r.state) for r in store.all()] == [(KEY, "working")]
    assert capsys.readouterr() == ("", "")


def test_without_the_flag_an_unknown_process_is_ignored(store) -> None:
    assert run(argv=("memory", "Stop")) == 0
    assert store.get(KEY).state == "working"
