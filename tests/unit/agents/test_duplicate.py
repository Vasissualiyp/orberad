import pytest

from agentctl_core import agents
from agentctl_core.agents import models, names
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor, DuplicateSpec

PERSON = Actor("cli", human=True)


@pytest.fixture(autouse=True)
def parts(monkeypatch):
    monkeypatch.setattr(models, "denied", lambda model: model == "banned")
    monkeypatch.setattr(names, "check", lambda name, records, **k: name)


def copy(rec, **spec):
    return agents.duplicate(rec, DuplicateSpec(**spec), actor=PERSON)


def test_same_parameters_and_lineage(env):
    old = env.start(model="opus", prompt="the first task")
    new = copy(old)
    launch = env.harness.launches[-1]
    assert (new.kind, new.cwd, new.model, new.origin) == ("memory", old.cwd, "opus", "duplicate")
    assert launch.prompt is None and new.handoff_from is None
    assert env.tmux.windows[-1]["session"] == env.tmux.windows[0]["session"]
    assert new.duplicate_of["ref"] == f"box1/{old.key}" and new.duplicate_of["at"]
    assert any('"agent.duplicated"' in line for line in env.journal())


def test_overrides(env, tmp_path):
    new = copy(env.start(), prompt="again", model="haiku", name="scribe", cwd=str(tmp_path))
    assert (new.model, new.name, new.cwd) == ("haiku", "scribe", str(tmp_path))
    assert env.harness.launches[-1].prompt == "again"


@pytest.mark.parametrize(
    ("fields", "spec", "code"),
    [
        ({}, {"prompt": "x" * 4001}, "bad_request"),
        ({}, {"model": "banned"}, "denied_model"),
        ({}, {"host": "box2"}, "unsupported"),
        ({}, {"expect_since": "earlier"}, "stale"),
        ({"cwd": ""}, {}, "bad_request"),
        ({"parent": "memory-1"}, {}, "subagent"),
    ],
)
def test_refusals(env, fields, spec, code):
    old = env.start()
    if fields:
        env.ctx.store.set_fields(old.key, fields, source="cli")
    with pytest.raises(Refused) as error:
        copy(old, **spec)
    assert error.value.code == code and len(env.harness.launches) == 1
