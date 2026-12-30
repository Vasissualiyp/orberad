"""A tap for an agent of another machine: what each side checks."""

from __future__ import annotations

import io
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agentctl_core.agents import rails, taps
from agentctl_core.agents.shown import digest
from agentctl_core.hosts import node, ops, protocol, route
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor, Answer

from .conftest import CHANNEL


def request(rec, **changes) -> bytes:
    """What box2 sends this machine for a tap."""
    args = {
        "answer": {"choice": "1", "label": "Yes"},
        "expect_since": rec.state_since,
        "shown": digest(rec),
        "channel": CHANNEL,
    }
    actor = {"surface": "plugin:sample-chat", "human": False, "agent": None, "role": "owner"}
    args |= {k: v for k, v in changes.items() if k in args}
    actor |= {k: v for k, v in changes.items() if k in actor}
    payload = {"action": "answer", "ref": f"box1/{rec.key}", "args": args, "actor": actor}
    return protocol.request("act", payload, sender="box2")


def serve(body: bytes, *, inside=lambda: None, over_ssh=lambda: True) -> dict:
    out = io.BytesIO()
    relay = lambda: "ssh" if over_ssh() else "none"  # noqa: E731
    node.serve(["act"], io.BytesIO(body), out, inside=inside, relay=relay)
    return json.loads(out.getvalue().decode().split(" ", 2)[2])


def test_a_listed_channel_answers_from_another_machine(chat) -> None:
    rec, before = chat.agent(), len(rails.TAPS)
    assert serve(request(rec))["ok"]
    assert len(chat.harness.answers) == 1 and len(rails.TAPS) == before  # none left over


@pytest.mark.parametrize(
    ("changes", "how"),
    [
        ({}, {"over_ssh": lambda: False}),
        ({}, {"inside": lambda: "box1/memory-0123456789ab"}),
        ({"agent": "box2/memory-0123456789ab"}, {}),
        ({"surface": "plugin:other-chat"}, {}),
        ({"surface": "cli"}, {}),
        ({"channel": "other-chat.owner", "surface": "plugin:other-chat"}, {}),
    ],
    ids=["no-ssh", "agent-here", "agent-there", "other-plugin", "cli", "not-listed"],
)
def test_the_node_refuses_who_may_not(chat, changes, how) -> None:
    answer = serve(request(chat.agent(), **changes), **how)
    assert answer["error"]["code"] in ("human_only", "inside_agent")
    assert chat.harness.answers == []


def test_the_node_itself_refuses_an_agent_of_the_other_machine(chat) -> None:
    answer = serve(request(chat.agent(), agent="box2/memory-0123456789ab"))
    assert answer["error"]["extra"] == {"channel": "refused"}  # before any tap
    assert chat.harness.answers == []


def test_a_hidden_process_has_no_sshd_above_it(chat) -> None:
    answer = serve(request(chat.agent()), over_ssh=rails.over_ssh)
    assert answer["error"]["code"] == "human_only" and chat.harness.answers == []


def test_called_inside_a_process_a_channel_is_never_believed(chat) -> None:
    rec = chat.agent()
    payload = protocol.read_request(request(rec), "act")
    with pytest.raises(Refused, match="ssh"):
        ops.BUILTIN["act"](payload)


def test_the_node_checks_the_digest_and_whole(chat) -> None:
    rec = chat.agent()
    assert serve(request(rec, shown="0" * 64))["error"]["code"] == "stale"
    partial = chat.agent(replace(rec.permission, whole=False))
    assert serve(request(partial))["error"]["code"] == "unsupported"
    assert chat.harness.answers == []


def far_machine(chat, monkeypatch, reply):
    """A record of box2 and a node there that answers `reply`; returns (record, what was sent)."""
    rec = replace(chat.agent(), host="box2")
    sent: list = []

    def remote(host, op, payload, actor, *more, **kwargs):
        sent.append((host, payload, actor))
        return reply(rec)

    monkeypatch.setattr(route, "resolve", lambda ref: rec)
    monkeypatch.setattr(route, "remote", remote)
    monkeypatch.setattr(route, "not_agentless", lambda found: found)
    monkeypatch.setattr(route, "agentless_conf", lambda found: None)
    handle = chat.handle
    monkeypatch.setattr(
        handle, "_ports", replace(handle._ports, find=lambda ref: "box2/" + rec.key)
    )
    return rec, sent


def test_a_tap_travels_as_the_plugin_and_no_person(chat, monkeypatch) -> None:
    device = chat.link()
    rec, sent = far_machine(chat, monkeypatch, lambda rec: rec)
    before = len(rails.TAPS)
    chat.answer(device, rec)
    ((host, payload, actor),) = sent
    assert host == "box2" and not actor.human and actor.surface == "plugin:sample-chat"
    assert payload["args"]["channel"] == CHANNEL and payload["args"]["shown"] == digest(rec)
    assert len(rails.TAPS) == before


@pytest.mark.parametrize(
    ("said", "code"),
    [
        (Refused("human_only", "only a person can do this"), "unsupported"),
        (Refused("human_only", "not listed there", channel="refused"), "human_only"),
    ],
    ids=["older-node", "refused-there"],
)
def test_what_the_other_machine_refuses(chat, monkeypatch, said, code) -> None:
    def reply(rec):
        raise said

    device = chat.link()
    rec, _ = far_machine(chat, monkeypatch, reply)
    with pytest.raises(Refused) as caught:
        chat.answer(device, rec)
    assert caught.value.code == code
    if code == "unsupported":
        assert str(caught.value) == "update actl on box2"


def test_only_a_live_tap_is_sent(chat, monkeypatch) -> None:
    rec, sent = far_machine(chat, monkeypatch, lambda rec: rec)
    fake = SimpleNamespace(channel=CHANNEL, ref=f"box2/{rec.key}")
    with pytest.raises(Refused):
        route.answer(rec.key, None, actor=None, expect_since=rec.state_since, shown="x", tap=fake)
    assert sent == []


def test_a_tap_for_another_agent_is_not_sent(chat, monkeypatch) -> None:
    rec, sent = far_machine(chat, monkeypatch, lambda rec: rec)
    answer, since = Answer(choice="1", label="Yes"), rec.state_since
    tap = taps.mint(CHANNEL, "box2/another", digest(rec), answer, lambda: True)
    actor = Actor("plugin:sample-chat")
    with pytest.raises(Refused):
        route.answer(rec.key, answer, actor=actor, expect_since=since, shown=digest(rec), tap=tap)
    assert sent == []
