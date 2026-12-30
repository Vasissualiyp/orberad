import hashlib

import pytest

from agentctl_core.agents.resolve import resolve
from agentctl_core.kernel.errors import Ambiguous, NotFound, Refused
from agentctl_core.model.types import Agent

ONE = Agent(key="claude-one", host="box1", kind="claude")
TWO = Agent(key="fake-two", host="box1", kind="fake")


def sid(rec: Agent) -> str:
    return hashlib.sha1((rec.host + rec.key).encode()).hexdigest()[:6]


@pytest.mark.parametrize("text", ["box1/claude-one", "claude-one", sid(ONE)])
def test_ref_key_and_sid(text) -> None:
    assert resolve(text, iter([ONE, TWO]), host="box1") is ONE


def test_a_key_wins_over_a_sid() -> None:
    named_like_a_sid = Agent(key=sid(ONE), host="box1", kind="fake")
    assert resolve(sid(ONE), [ONE, named_like_a_sid], host="box1") is named_like_a_sid


def test_several_matches_are_listed() -> None:
    with pytest.raises(Ambiguous) as caught:
        resolve("claude-one", [ONE, ONE], host="box1")
    assert caught.value.candidates == ("box1/claude-one", "box1/claude-one")


@pytest.mark.parametrize("text", ["claude-none", "", "box1/", "claude-on", "box1/" + sid(ONE)])
def test_not_found(text) -> None:
    with pytest.raises(NotFound):
        resolve(text, [ONE, TWO], host="box1")


def test_another_host_is_refused() -> None:
    with pytest.raises(Refused) as caught:
        resolve("box2/claude-one", [ONE], host="box1")
    assert caught.value.code == "unsupported"


OTTER = Agent(key="claude-otter", host="box1", kind="claude", name="otter")


@pytest.mark.parametrize("text", ["otter", "OTTER", "ott", "box1/otter"])
def test_a_name_or_its_prefix(text) -> None:
    assert resolve(text, iter([ONE, OTTER]), host="box1") is OTTER


def test_a_key_wins_over_a_name() -> None:
    called_like_a_key = Agent(key="fake-x", host="box1", kind="fake", name="claude-one")
    assert resolve("claude-one", [called_like_a_key, ONE], host="box1") is ONE


def test_two_names_with_the_prefix_are_ambiguous() -> None:
    other = Agent(key="fake-ox", host="box1", kind="fake", name="ottilie")
    with pytest.raises(Ambiguous, match=r"otter.*ottilie|ottilie.*otter") as caught:
        resolve("ott", [OTTER, other], host="box1")
    assert caught.value.candidates == ("box1/claude-otter", "box1/fake-ox")
