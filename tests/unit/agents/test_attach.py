import importlib

import pytest

from agentctl_core import agents
from agentctl_core.kernel import config
from agentctl_core.kernel.contrib import AttachOpener
from agentctl_core.kernel.errors import NotFound, Refused

attach = importlib.import_module("agentctl_core.agents.attach")


@pytest.fixture
def rec(env, monkeypatch):
    env.tmux.tmux_bin = "tmux"
    monkeypatch.setattr(attach, "_openers", {})
    return env.start()


def configure(env, text: str) -> None:
    env.ctx.paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    env.ctx.paths.config_file.write_text(f"[attach]\n{text}\n")
    env.ctx.config = config.load(env.ctx.paths)


def test_the_base_command_and_a_template(env, rec) -> None:
    base = ["tmux", "-S", str(env.tmux.socket), "attach-session", "-t", "actl-demo-project:0"]
    assert agents.attach_command(rec) == base
    configure(env, 'command = "term -T {session}:{window} -e {attach} # {ref}"')
    shown = agents.attach_command(rec)
    assert shown[:4] == ["term", "-T", "actl-demo-project:0", "-e"] and shown[4:10] == base
    assert shown[-1] == f"box1/{rec.key}"
    assert agents.attach_command(rec, here=True) == base


def test_an_opener_wins(env, rec) -> None:
    configure(env, 'command = "term {attach}"\nopener = "win"')
    with pytest.raises(NotFound):
        agents.attach_command(rec)
    attach.install_openers([AttachOpener("win", lambda r: ["open", r.key])])
    assert agents.attach_command(rec) == ["open", rec.key]
    assert agents.attach_command(rec, here=True)[0] == "tmux"  # not the opener


def test_a_dead_agent_has_no_terminal(env, rec) -> None:
    env.ctx.store.set_state(rec.key, "dead", source="t", event="t")
    with pytest.raises(Refused) as caught:
        agents.attach_command(f"box1/{rec.key}")
    assert caught.value.code == "dead"
