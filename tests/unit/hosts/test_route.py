"""Finding agents anywhere in the fleet and routing each operation to the machine that holds it."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.hosts import agentless, fleet, inventory, node, route
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import ActlError, Ambiguous, NotFound, Refused
from agentctl_core.model import ids, types
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Actor, Agent, Answer, PaneText, StartSpec, TurnPage
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

PERSON = Actor("cli", human=True, device="phone")
SENT = {"surface": "cli", "human": True, "agent": None, "role": "owner"}


def agent(host: str, ident: str, **fields) -> Agent:
    return Agent(key=f"memory-{ident}", host=host, kind="memory", **fields)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    tmux, harness = FakeTmux(), InMemoryHarness()
    ctx = make_context(tmp_path, tmux=tmux, clock=FakeClock())
    restores = [records.use(ctx), install_harness(harness)]
    confs = [
        HostConf("box1", local=True),
        HostConf("box2", "box2"),
        HostConf("box3", "box3"),
    ]
    far: dict[str, list[Agent]] = {"box2": [], "box3": []}
    calls: list[tuple[str, str, dict]] = []
    replies: dict[str, object] = {}
    timeouts: dict[str, float] = {}

    def call(host, op, payload, timeout=20.0):
        if op == "dump":
            return {"records": to_dict(far[host])}
        calls.append((host, op, payload))
        timeouts[payload.get("action", op)] = timeout
        reply = replies.get(op)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def get(name, config=None):
        found = next((c for c in confs if c.name == name), None)
        if found is None:
            raise NotFound(f"no host {name!r}")
        return found

    monkeypatch.setattr(inventory, "hosts", lambda config=None: tuple(confs))
    monkeypatch.setattr(inventory, "get", get)
    monkeypatch.setattr(node, "call", call)
    fleet.forget()

    def local(ident: str = "here", **fields) -> Agent:
        return ctx.store.create(agent("box1", ident, **fields))

    yield SimpleNamespace(
        ctx=ctx,
        tmux=tmux,
        harness=harness,
        confs=confs,
        far=far,
        calls=calls,
        replies=replies,
        timeouts=timeouts,
        local=local,
    )
    fleet.forget()
    for restore in reversed(restores):
        restore()


def test_resolve_host_key_local_and_remote(env) -> None:
    env.local()
    env.far["box2"] = [agent("box2", "far")]
    assert route.resolve("  box1/memory-here ").host == "box1"
    assert route.resolve("box2/memory-far") == env.far["box2"][0]
    with pytest.raises(NotFound, match="on box2"):
        route.resolve("box2/memory-none")
    with pytest.raises(NotFound):
        route.resolve("box1/memory-none")


def test_resolve_unknown_host_not_found(env) -> None:
    with pytest.raises(NotFound, match="no host 'box9'"):
        route.resolve("box9/memory-far")
    with pytest.raises(NotFound, match="no agent 'nobody'"):
        route.resolve("nobody")


def test_bare_key_on_two_hosts_ambiguous(env) -> None:
    env.far["box2"] = [agent("box2", "twin")]
    env.far["box3"] = [agent("box3", "twin")]
    with pytest.raises(Ambiguous) as caught:
        route.resolve("memory-twin")
    assert caught.value.candidates == ("box2/memory-twin", "box3/memory-twin")


def test_a_local_key_needs_no_other_host(env, monkeypatch: pytest.MonkeyPatch) -> None:
    env.local()
    monkeypatch.setattr(fleet, "host_data", lambda **kw: pytest.fail("asked the fleet"))
    assert route.resolve("memory-here").host == "box1"


def test_sid_tier_then_name_tier(env) -> None:
    far = agent("box2", "far", name="Builder")
    sid = ids.sid("box2", far.key)
    env.far["box2"] = [far]
    env.far["box3"] = [agent("box3", "other", name=sid)]
    assert route.resolve(sid).host == "box2"  # a sid wins over a name
    assert route.resolve("builder").key == "memory-far"


def test_name_prefers_the_single_live_one(env) -> None:
    env.local("old", name="build", state="dead")
    env.far["box2"] = [agent("box2", "new", name="build")]
    assert route.resolve("build").key == "memory-new"
    env.far["box3"] = [agent("box3", "also", name="build")]
    fleet.touch("box3")
    with pytest.raises(Ambiguous):
        route.resolve("build", max_age=0)


def test_old_data_first_then_fresh_and_get_passes_the_age_on(env) -> None:
    env.far["box2"] = [agent("box2", "far")]
    assert route.get("box2/memory-far").state == "idle"
    env.far["box2"] = [agent("box2", "far", state="working"), agent("box2", "late")]
    env.ctx.clock.advance(30)
    assert route.get("box2/memory-far").state == "idle"
    assert route.get("box2/memory-far", max_age=2).state == "working"
    env.far["box2"] = [agent("box2", "later")]
    env.ctx.clock.advance(30)
    assert route.resolve("memory-later").host == "box2"


@pytest.mark.parametrize("text", ["", "   ", "x" * 201])
def test_too_long_or_empty_bad_request(env, text) -> None:
    with pytest.raises(Refused) as caught:
        route.resolve(text)
    assert caught.value.code == "bad_request"


def test_local_ops_call_agents(env) -> None:
    project = env.ctx.paths.home
    rec = route.start(StartSpec(kind="memory", cwd=str(project), actor=PERSON))
    ref = f"box1/{rec.key}"
    assert route.send(rec.key, "hello", actor=PERSON).state == "working"
    assert env.harness.submitted == [(rec.key, "hello")]
    env.tmux.screen = "screen"
    assert route.peek(ref, actor=PERSON).text == "screen"
    with pytest.raises(NotFound, match="no transcript"):
        route.transcript(ref, actor=PERSON)
    assert route.set_user_fields(ref, {"pinned": True}, actor=PERSON).pinned
    with pytest.raises(Refused) as caught:
        route.answer(ref, Answer(choice="1"), actor=PERSON, expect_since="x")
    assert caught.value.code == "stale"  # reached agents.answer, which checks the time
    assert route.kill(ref, actor=PERSON).state == "dead"
    assert env.calls == []


def test_remote_ops_send_payload_with_actor_and_touch(env, monkeypatch) -> None:
    env.far["box2"] = [agent("box2", "far")]
    ref = "box2/memory-far"
    env.replies["act"] = {"agent": to_dict(agent("box2", "far", state="working"))}
    env.replies["peek"] = {"pane": to_dict(PaneText("seen", pane_id="%1"))}
    env.replies["transcript"] = {"page": to_dict(TurnPage(turns=(), cursor=""))}
    touched: list[str] = []
    monkeypatch.setattr(fleet, "touch", touched.append)

    assert route.send("memory-far", "hi", actor=PERSON, expect_since="s").state == "working"
    route.kill(ref, actor=PERSON)
    route.answer(ref, Answer(choice="1"), actor=PERSON, expect_since="s")
    route.set_user_fields(ref, {"name": "n"}, actor=PERSON)
    assert route.delete(ref, actor=PERSON) == ref
    env.ctx.clock.advance(1)  # this box2 deletes nothing: asked again, it still has the agent
    route.revive(ref, actor=PERSON)
    route.set_model(ref, "small", actor=PERSON)
    assert touched == ["box2"] * 7
    assert route.peek(ref, actor=PERSON, lines=5).text == "seen"
    assert route.transcript(ref, actor=PERSON, limit=3).turns == ()
    assert len(touched) == 7  # reading changes nothing

    assert [(c[1], c[2].get("action"), c[2].get("args")) for c in env.calls] == [
        ("act", "send", {"text": "hi", "expect_since": "s", "enter": True, "force": False}),
        ("act", "kill", {"expect_since": None}),
        ("act", "answer", {"answer": to_dict(Answer(choice="1")), "expect_since": "s"}),
        ("act", "set_user_fields", {"fields": {"name": "n"}}),
        ("act", "delete", {}),
        ("act", "revive", {"expect_since": None}),
        ("act", "set_model", {"model": "small"}),
        ("peek", None, None),
        ("transcript", None, None),
    ]
    assert all(c[2]["actor"] == SENT and c[2]["ref"] == ref for c in env.calls)
    assert env.calls[7][2]["lines"] == 5 and env.calls[8][2]["limit"] == 3


def test_a_failed_remote_write_still_polls_again(env, monkeypatch) -> None:
    env.far["box2"] = [agent("box2", "far")]
    env.replies["act"] = ActlError("box2: garbled")  # the kill may have happened all the same
    touched: list[str] = []
    monkeypatch.setattr(fleet, "touch", touched.append)
    with pytest.raises(ActlError, match="garbled"):
        route.kill("box2/memory-far", actor=PERSON)
    assert touched == ["box2"]


@dataclass(frozen=True)
class Spec:
    prompt: str = "go"


def test_lifecycle_crosses_with_the_spec_as_arguments(env, monkeypatch) -> None:
    env.far["box2"] = [agent("box2", "far")]
    env.replies["act"] = {"agent": to_dict(agent("box2", "copy"))}
    assert route.duplicate("memory-far", Spec(), actor=PERSON).key == "memory-copy"
    route.handoff("memory-far", Spec("on"), actor=PERSON)
    assert [(c[2]["action"], c[2]["args"]) for c in env.calls] == [
        ("duplicate", {"prompt": "go"}),
        ("handoff", {"prompt": "on"}),
    ]
    monkeypatch.setattr(types, "HandoffPreview", Spec, raising=False)
    env.replies["act"] = {"preview": {"prompt": "brief"}}
    assert route.handoff_preview("memory-far", Spec(), actor=PERSON) == Spec("brief")


def test_local_lifecycle_calls_agents_or_is_planned(env, monkeypatch) -> None:
    rec = env.local()
    calls = []
    monkeypatch.setattr(
        agents, "duplicate", lambda *a, **k: calls.append((a, k)) or rec, raising=False
    )
    assert route.duplicate("memory-here", Spec(), actor=PERSON) == rec
    assert calls == [(("box1/memory-here", Spec()), {"actor": PERSON})]

    def planned(*args, **kwargs):
        raise NotImplementedError("planned: reviving")

    monkeypatch.setattr(agents, "revive", planned, raising=False)
    with pytest.raises(Refused) as caught:
        route.revive("memory-here", actor=PERSON)
    assert caught.value.code == "planned"


def test_delete_planned_until_agents_delete(env, monkeypatch: pytest.MonkeyPatch) -> None:
    env.local()
    monkeypatch.delattr(agents, "delete", raising=False)
    with pytest.raises(Refused) as caught:
        route.delete("memory-here", actor=PERSON)
    assert caught.value.code == "planned"
    seen = []

    def delete(ref, *, actor):
        seen.append(ref)

    monkeypatch.setattr(agents, "delete", delete, raising=False)
    route.delete("memory-here", actor=PERSON)
    assert seen == ["box1/memory-here"]


@pytest.mark.parametrize(
    "reply",
    [
        {"agent": to_dict(agent("box3", "far"))},
        {"agent": {**to_dict(agent("box2", "far")), "key": "../x"}},
        {"agent": None},
        {},
    ],
)
def test_remote_result_of_other_host_is_garbled(env, reply) -> None:
    env.far["box2"] = [agent("box2", "far")]
    env.replies["act"] = reply
    with pytest.raises(Refused) as caught:
        route.kill("box2/memory-far", actor=PERSON)
    assert (caught.value.code, caught.value.extra["status"]) == ("host_down", "garbled")


def pane(env, monkeypatch) -> list:
    env.confs[1] = HostConf("box2", "box2", mode="agentless")
    seen: list = []
    rec = Agent(key="tmux-1", host="box2", kind="tmux", x={"agentless": True, "pane": "%1"})
    monkeypatch.setattr(agentless, "panes", lambda conf, **kw: [rec])
    monkeypatch.setattr(
        agentless, "send", lambda conf, p, text, enter=True: seen.append((p, text, enter))
    )
    monkeypatch.setattr(
        agentless, "capture", lambda conf, p, **kw: PaneText(f"{p} {kw['lines']}", pane_id=p)
    )
    return seen


def test_agentless_send_peek_and_refusals(env, monkeypatch) -> None:
    seen = pane(env, monkeypatch)
    ref = "box2/tmux-1"
    assert route.get(ref).key == "tmux-1"
    assert route.send(ref, "ls\x1b[31m", actor=PERSON, enter=False).key == "tmux-1"
    assert seen == [("%1", "ls[31m", False)]  # no control characters reach the pane
    assert route.peek(ref, actor=PERSON, lines=7).text == "%1 7"
    refused = [
        lambda: route.kill(ref, actor=PERSON),
        lambda: route.transcript(ref, actor=PERSON),
        lambda: route.set_user_fields(ref, {}, actor=PERSON),
        lambda: route.delete(ref, actor=PERSON),
        lambda: route.duplicate(ref, Spec(), actor=PERSON),
        lambda: route.start(StartSpec(kind="memory", cwd="/", actor=PERSON, host="box2")),
    ]
    for attempt in refused:
        with pytest.raises(Refused) as caught:
            attempt()
        assert caught.value.code == "unsupported"
    assert env.calls == []


def test_viewer_refused_on_agentless_send(env, monkeypatch) -> None:
    seen = pane(env, monkeypatch)
    viewer = Actor("web", human=True, role="viewer")
    with pytest.raises(Refused) as caught:
        route.send("box2/tmux-1", "rm", actor=viewer)
    assert (caught.value.code, seen) == ("viewer", [])
    assert route.peek("box2/tmux-1", actor=viewer).pane_id == "%1"


@pytest.mark.parametrize(
    "actor", [Actor("mcp", agent="box1/memory-here"), Actor("mcp", agent="unknown"), Actor("core")]
)
def test_only_a_person_types_into_an_agentless_pane(env, monkeypatch, actor) -> None:
    # what runs there is often a shell, and an agent's text would run as commands
    seen = pane(env, monkeypatch)
    with pytest.raises(Refused) as caught:
        route.send("box2/tmux-1", "hi", actor=actor)
    assert caught.value.code == ("human_only" if actor.agent is None else "inside_agent")
    assert seen == []


def test_starts_get_a_longer_time_out(env, monkeypatch) -> None:
    env.far["box2"].append(agent("box2", "far"))
    env.replies["start"] = env.replies["act"] = {"agent": to_dict(agent("box2", "new"))}
    monkeypatch.setattr(types, "DuplicateSpec", Spec, raising=False)
    monkeypatch.setattr(types, "HandoffSpec", Spec, raising=False)
    route.start(StartSpec(kind="memory", cwd="/", actor=PERSON, host="box2"))
    route.duplicate("box2/memory-far", Spec(), actor=PERSON)
    route.handoff("box2/memory-far", Spec(), actor=PERSON)
    route.send("box2/memory-far", "hi", actor=PERSON)
    assert env.timeouts == {"start": 60.0, "duplicate": 60.0, "handoff": 60.0, "send": 20.0}


def test_a_host_that_just_failed_is_not_waited_for_again(env, monkeypatch) -> None:
    env.far["box2"].append(agent("box2", "far"))
    assert route.get("box2/memory-far").host == "box2"
    asked = node.call

    def hanging(host, op, payload, timeout=20.0):
        if op == "dump":
            raise Refused("host_down", "box2 did not answer", host=host, status="timeout")
        return asked(host, op, payload, timeout)

    monkeypatch.setattr(node, "call", hanging)
    env.ctx.clock.advance(fleet.FRESH_S + 1)
    fleet.host_data()  # the poll fails: the host is backed off
    with pytest.raises(Refused) as caught:
        route.send("box2/memory-far", "hi", actor=PERSON)
    assert (caught.value.code, caught.value.extra["status"]) == ("host_down", "timeout")
    assert "box2 did not answer" in str(caught.value)
    assert env.calls == []
    env.ctx.clock.advance(fleet.BACKOFF_S[0] + 1)  # its back-off is over: asked again
    monkeypatch.setattr(node, "call", asked)
    env.replies["act"] = {"agent": to_dict(agent("box2", "far"))}
    assert route.send("box2/memory-far", "hi", actor=PERSON).host == "box2"


def test_a_call_that_timed_out_backs_the_host_off(env) -> None:
    env.far["box2"].append(agent("box2", "far"))
    assert route.get("box2/memory-far").host == "box2"
    env.replies["act"] = Refused("host_down", "box2 did not answer", host="box2", status="timeout")
    for _ in range(2):  # the second is refused without asking
        with pytest.raises(Refused, match="did not answer"):
            route.send("box2/memory-far", "hi", actor=PERSON)
    assert len(env.calls) == 1
    env.replies["act"] = Refused("busy", "it is busy")  # an answer: the host is up
    env.ctx.clock.advance(fleet.BACKOFF_S[0] + 1)
    for _ in range(2):
        with pytest.raises(Refused, match="busy"):
            route.send("box2/memory-far", "hi", actor=PERSON)
    assert len(env.calls) == 3


def test_start_remote_strips_host(env, monkeypatch) -> None:
    env.replies["start"] = {"agent": to_dict(agent("box2", "new"))}
    touched: list[str] = []
    monkeypatch.setattr(fleet, "touch", touched.append)
    spec = StartSpec(kind="memory", cwd="~/app", actor=PERSON, host="box2", prompt="go")
    assert route.start(spec).key == "memory-new"
    ((host, op, payload),) = env.calls
    body = to_dict(replace(spec, host=None))
    del body["actor"]
    assert (host, op, payload) == ("box2", "start", {"spec": body, "actor": SENT})
    assert touched == ["box2"]
    with pytest.raises(NotFound):
        route.start(replace(spec, host="box9"))


def test_the_labels_of_an_agent_are_checked_before_a_start_is_relayed(env) -> None:
    env.replies["start"] = {"agent": to_dict(agent("box2", "new"))}
    lead = Actor("plugin:runner", agent="box1/memory-lead")
    spec = StartSpec(kind="memory", cwd="~/app", actor=lead, host="box2", origin="runner")
    route.start(spec)
    assert env.calls[-1][2]["spec"]["origin"] == "runner"
    with pytest.raises(Refused):
        route.start(replace(spec, actor=Actor("cli", agent="unknown")))
    assert len(env.calls) == 1


def test_a_message_to_another_machine_takes_the_senders_hop_along(env) -> None:
    env.local(last_prompt="[actl-message from=box2/x hop=1/3]\nhi")
    env.far["box2"] = [agent("box2", "far")]
    env.replies["act"] = {"agent": to_dict(agent("box2", "far", state="working"))}
    route.send("box2/memory-far", "go", actor=Actor("mcp", agent="box1/memory-here"))
    route.send("box2/memory-far", "go", actor=PERSON)
    first, second = (payload["actor"] for _, _, payload in env.calls)
    assert (first["agent"], first["hop"]) == ("box1/memory-here", 2)
    assert "hop" not in second
