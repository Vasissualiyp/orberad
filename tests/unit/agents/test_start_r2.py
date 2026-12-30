import importlib
import shlex
from pathlib import Path

import pytest

from agentctl_core.kernel import config
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.model.types import Actor, Launch

start_module = importlib.import_module("agentctl_core.agents.start")


def configure(env, text: str) -> None:
    env.ctx.paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    env.ctx.paths.config_file.write_text(text)
    env.ctx.config = config.load(env.ctx.paths)


def test_no_value_reaches_the_tmux_command(env) -> None:
    secret = "s3cr'et value\nsecond line"
    rec = env.start(env={"TOKEN": secret})
    window = env.tmux.windows[0]
    assert window["env"] == {} and secret not in " ".join(window["argv"])
    script = (Path(rec.run_dir) / "launch.sh").read_text()
    assert f"export TOKEN={shlex.quote(secret)}\n" in script
    assert script.index("export ACTL_AGENT=") < script.index("\nexec ")


def test_a_variable_name_the_shell_cannot_export_is_refused(env) -> None:
    with pytest.raises(HarnessError, match="variable name"):
        env.start(env={"A;B": "x"})
    assert env.ctx.store.all() == []


def test_a_harness_that_cannot_take_a_first_prompt(env, monkeypatch) -> None:
    monkeypatch.setattr(
        env.harness, "launch", lambda spec: Launch(("memory",), prompt_in_argv=False)
    )
    with pytest.raises(HarnessError, match="cannot take a first prompt"):
        env.start(prompt="hello")
    assert env.ctx.store.all() == [] and env.tmux.windows == []
    assert env.start().state == "idle"  # without a prompt it starts


def test_names_and_recent_directories(env, monkeypatch) -> None:
    seen = []

    def assign(rec, *, successor_of=None):
        seen.append(successor_of)
        return {"name": "otter", "name_seq": 3}

    remembered: list[str] = []
    monkeypatch.setattr(start_module, "assign_name", assign)
    monkeypatch.setattr(start_module, "remember", remembered.append)
    first = env.start()
    assert (first.name, first.name_seq) == ("otter", 3)
    env.start(successor_of=f"box1/{first.key}")
    assert seen[0] is None and seen[1].key == first.key
    assert remembered == [first.cwd, first.cwd]


def test_a_denied_model_is_refused_before_anything_is_created(env, monkeypatch) -> None:
    def resolve(kind, model):
        raise Refused("denied_model", f"{model} is denied")

    monkeypatch.setattr(start_module, "resolve_model", resolve)
    with pytest.raises(Refused):
        env.start(model="m1")
    assert env.ctx.store.all() == [] and env.journal() == []


@pytest.mark.parametrize(
    ("kind", "setting", "actor", "marked"),
    [
        ("claude", "true", Actor("cli", human=True), True),
        ("claude", "false", Actor("cli", human=True), False),
        ("claude", "true", Actor("mcp", agent="box1/claude-parent"), False),
        ("memory", "true", Actor("cli", human=True), False),
    ],
)
def test_the_pretrust_marker(env, kind, setting, actor, marked) -> None:
    configure(env, f"[harness.claude]\npretrust = {setting}\n")
    env.harness.id = kind
    from agentctl_core.testing.agents import install_harness

    restore = install_harness(env.harness)
    try:
        rec = env.start(actor=actor, kind=kind)
    finally:
        restore()
    assert (Path(rec.run_dir) / "pretrust").exists() is marked
