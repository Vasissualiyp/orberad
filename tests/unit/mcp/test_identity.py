from dataclasses import replace
from pathlib import Path

import pytest

from agentctl_core.agents import records, stamp
from agentctl_core.kernel.errors import Refused
from agentctl_core.mcp import identity
from agentctl_core.model.types import Agent
from agentctl_core.testing.agents import make_context

KEY = "fake-000000000001"


@pytest.fixture
def ctx(tmp_path: Path):
    context = make_context(tmp_path)
    restore = records.use(context)
    context.store.create(Agent(key=KEY, host="box1", kind="fake"))
    yield context
    restore()


def _caller(prompt: str) -> identity.Caller:
    found = identity.caller({"ACTL_AGENT": KEY})
    return replace(found, record=replace(found.record, last_prompt=prompt))


def test_known_caller_from_env_and_record(ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTL_AGENT", KEY)
    found = identity.caller()
    assert found.ref == f"box1/{KEY}" and found.record.key == KEY
    actor = found.actor
    assert (actor.surface, actor.human, actor.agent, actor.role) == (
        "mcp",
        False,
        found.ref,
        "owner",
    )


@pytest.mark.parametrize("key", [None, "", "a/b", "..", "x" * 81, "fake-000000000002"])
def test_missing_or_bad_key_unknown(ctx, key: str | None) -> None:
    found = identity.caller({} if key is None else {"ACTL_AGENT": key})
    assert found.ref is None and found.record is None and found.actor.agent == "unknown"


def test_a_tmux_pane_is_never_a_caller(ctx) -> None:
    ctx.store.create(Agent(key="tmux-1", host="box1", kind="tmux"))
    assert identity.caller({"ACTL_AGENT": "tmux-1"}).ref is None


def test_hop_from_last_prompt_and_reset_by_person(ctx) -> None:
    stamped = "[actl-message from=box1/fake-2 hop=2/3]\nplease look"
    assert stamp.hop_of(_caller(stamped).record) == 2
    assert identity.stamp(_caller(stamped), "ok").startswith(
        f"[actl-message from=box1/{KEY} hop=3/3]"
    )
    for typed in ("please look", "see [actl-message from=x hop=2/3]", ""):
        assert stamp.hop_of(_caller(typed).record) == 0
    assert stamp.hop_of(None) == 0


def test_hop_four_refused(ctx) -> None:
    """Two agents that answer each other stop after three messages."""
    text = "ping"
    for hop in (1, 2, 3):
        text = identity.stamp(_caller(text), "pong")
        assert f"hop={hop}/3]" in text
    with pytest.raises(Refused) as refused:
        identity.stamp(_caller(text), "pong")
    assert refused.value.code == "hop_limit"


def test_stamp_format_and_text_bounds(ctx) -> None:
    sent = identity.stamp(_caller(""), "a\x1b[31m\x00b\n\tc")
    assert sent == f"[actl-message from=box1/{KEY} hop=1/3]\na[31mb\n\tc"
    assert stamp.STAMP_RE.match(sent)
    assert identity.stamp(_caller(""), "x" * 4000).endswith("x" * 4000)
    for bad in ("", "  \n", "\x00\x07", "x" * 4001):
        with pytest.raises(Refused) as refused:
            identity.stamp(_caller(""), bad)
        assert refused.value.code == "bad_request"


def test_unknown_caller_stamped_unknown(ctx) -> None:
    assert identity.stamp(identity.caller({}), "hi") == "[actl-message from=unknown hop=1/3]\nhi"
