"""StartSpec.tools "read": a harness that cannot promise it refuses, and the record keeps it."""

from __future__ import annotations

import importlib
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agentctl_core import agents
from agentctl_core.harness.claude import HARNESS as CLAUDE
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor, DuplicateSpec, LaunchSpec, StartSpec

revive = importlib.import_module("agentctl_core.agents.revive")
start = importlib.import_module("agentctl_core.agents.start")
PERSON = Actor("cli", human=True)


def read_only(env) -> None:
    env.harness.caps = env.harness.caps | {"read_only"}
    env.harness.tool_flags = frozenset({"--yolo", "--tools"})


def test_a_harness_without_the_cap_refuses_reading_only(env) -> None:
    with pytest.raises(Refused) as caught:
        env.start(tools="read")
    assert caught.value.code == "bad_request"
    assert "In memory cannot start with reading tools only" in str(caught.value)
    assert env.harness.launches == [] and list(env.ctx.store.all()) == []


@pytest.mark.parametrize("tools", ["", "none", "READ", "write"])
def test_only_all_and_read(env, tools) -> None:
    read_only(env)
    with pytest.raises(Refused, match="tools must be"):
        env.start(tools=tools)


def test_reading_only_is_kept_on_the_record_and_launched(env) -> None:
    read_only(env)
    rec = env.start(tools="read", args=("--verbose",))
    assert rec.tools == "read" and env.harness.launches[-1].tools == "read"
    assert env.start().tools == "all" and env.harness.launches[-1].tools == "all"


@pytest.mark.parametrize("args", [("--yolo",), ("--tools=Bash",), ("--verbose", "--tools", "x")])
def test_own_tool_flags_cannot_go_with_reading_only(env, args) -> None:
    read_only(env)
    with pytest.raises(Refused, match="cannot go with"):
        env.start(tools="read", args=args)
    assert env.start(args=args).tools == "all"  # with every tool they are the caller's affair


def test_a_revive_and_a_duplicate_keep_reading_only(env, monkeypatch) -> None:
    monkeypatch.setattr(revive, "_alive", lambda pid: False)
    read_only(env)
    rec = env.start(tools="read")
    rec = env.ctx.store.set_fields(rec.key, {"session_id": "s1"}, source="t")
    env.tmux.live.clear()
    env.ctx.store.set_state(rec.key, "dead", source="watch", event="watch")
    agents.revive(f"box1/{rec.key}", actor=PERSON)
    assert env.harness.launches[-1].tools == "read"
    env.harness.caps = env.harness.caps - {"read_only"}  # the harness lost it meanwhile
    env.tmux.live.clear()
    env.ctx.store.set_state(rec.key, "dead", source="watch", event="watch")
    with pytest.raises(Refused, match="reading tools only"):
        agents.revive(f"box1/{rec.key}", actor=PERSON)
    read_only(env)
    copy = agents.duplicate(f"box1/{rec.key}", DuplicateSpec(), actor=PERSON)
    assert copy.tools == "read" and env.harness.launches[-1].tools == "read"


def test_claude_reads_with_an_allow_list_and_core_s_own_mcp_server_only() -> None:
    spec = LaunchSpec(
        "claude-0123456789ab",
        "box1/claude-0123456789ab",
        "claude",
        "/srv",
        "/r",
        ("actl", "hook"),
        mcp={"name": "agentctl", "command": ["actl", "mcp"]},
    )
    assert "--tools" not in CLAUDE.launch(spec).argv
    read = CLAUDE.launch(replace(spec, tools="read", model="opus", prompt="look"))
    assert read.argv == (
        "claude",
        "--settings",
        "/r/claude-settings.json",
        "--mcp-config",
        "/r/claude-mcp.json",
        "--tools",
        "Read,Grep,Glob",
        "--strict-mcp-config",
        "--model",
        "opus",
        "--",
        "look",
    )
    without = CLAUDE.launch(replace(spec, tools="read", mcp=None)).argv
    assert without[-3:] == ("--tools", "Read,Grep,Glob", "--strict-mcp-config")  # no MCP at all
    assert "read_only" in CLAUDE.caps


@pytest.mark.parametrize(
    "flag",
    [
        "--mcp-config",
        "--strictMcpConfig",
        "--agent",
        "--agents",
        "--plugin-dir",
        "--pluginDir",
        "--plugin-url",
        "--pluginUrl",
        "--add-dir",
        "--addDir",
        "--dangerously-skip-permissions",
        "--allowed-tools",
        "--tools",
    ],
)
def test_claude_refuses_flags_that_widen_reading_only(flag) -> None:
    with pytest.raises(Refused, match="cannot go with"):
        start._check_tools("read", CLAUDE, (f"{flag}=x",))
    with pytest.raises(Refused, match=r"in harness\.claude\.args"):
        start._check_tools("read", CLAUDE, (), {"args": ["--verbose", flag, "x"]})
    with pytest.raises(Refused, match=r"in harness\.claude\.command"):
        start._check_tools("read", CLAUDE, (), {"command": f"claude {flag} x"})
    start._check_tools("all", CLAUDE, (flag,), {"args": [flag]})  # every tool: the caller's affair


@pytest.fixture
def reader(env):
    """A full agent that the agent `reader` started; then `reader` gets reading tools only."""
    read_only(env)
    parent = env.start()
    actor = Actor("mcp", human=False, agent=f"box1/{parent.key}")
    full = env.start(actor=actor)
    assert full.tools == "all" and full.spawned_by == f"box1/{parent.key}"
    parent = env.ctx.store.set_fields(parent.key, {"tools": "read"}, source="t")
    return SimpleNamespace(rec=parent, actor=actor, full=full)


def test_an_mcp_start_by_a_reading_agent_reads_too(env, reader, monkeypatch) -> None:
    from agentctl_core import groups
    from agentctl_core.hosts import route
    from agentctl_core.mcp import writes
    from agentctl_core.mcp.identity import Caller

    started = lambda spec: groups.StartResult(route.start(spec), None, None, None)  # noqa: E731
    monkeypatch.setattr(writes.groups, "start", started)
    caller = Caller(reader.actor, reader.actor.agent, reader.rec)
    done = writes.spawn({"kind": "memory", "cwd": str(env.project)}, caller)
    assert env.ctx.store.get(done["ref"].split("/")[1]).tools == "read"
    assert env.harness.launches[-1].tools == "read"


def test_duplicate_and_handoff_by_a_reading_agent_read_too(env, reader, monkeypatch) -> None:
    from agentctl_core.agents import gitx
    from agentctl_core.model.types import HandoffSpec, TurnPage

    copy = agents.duplicate(f"box1/{reader.full.key}", DuplicateSpec(), actor=reader.actor)
    assert copy.tools == "read" and env.harness.launches[-1].tools == "read"
    monkeypatch.setattr(gitx, "exclude", lambda cwd, *a: True)
    monkeypatch.setattr(gitx, "state", lambda cwd: {"repo": False})
    monkeypatch.setattr(env.harness, "transcript", lambda *a, **k: TurnPage((), "c"))
    done = agents.handoff(f"box1/{reader.full.key}", HandoffSpec(), actor=reader.actor)
    new = env.ctx.store.get(done["to"].split("/")[1] if isinstance(done, dict) else done.key)
    assert new.tools == "read" and env.harness.launches[-1].tools == "read"


def test_a_start_sent_to_another_machine_says_read(env, reader, monkeypatch) -> None:
    from agentctl_core.hosts import inventory, route

    sent = []
    monkeypatch.setattr(inventory, "own", lambda: "box1")
    monkeypatch.setattr(inventory, "get", lambda host, config=None: SimpleNamespace(mode="node"))
    monkeypatch.setattr(
        route, "remote", lambda host, op, payload, actor, want: sent.append(payload)
    )
    monkeypatch.setattr(route.fleet, "interface_of", lambda host: "1.5")
    spec = StartSpec(kind="memory", cwd="~", actor=reader.actor, host="box2")
    route.start(spec)
    assert sent[0]["spec"]["tools"] == "read"
    route.start(StartSpec(kind="memory", cwd="~", actor=PERSON, host="box2"))
    assert sent[1]["spec"]["tools"] == "all"


def test_a_harness_without_the_cap_says_why(env, reader) -> None:
    env.harness.caps = env.harness.caps - {"read_only"}
    with pytest.raises(Refused, match=r"agents that box1/\S+ starts get no more tools"):
        env.start(actor=reader.actor)


def test_a_full_agent_and_an_unknown_caller_start_as_asked(env) -> None:
    read_only(env)
    parent = env.start()
    assert env.start(actor=Actor("mcp", human=False, agent=f"box1/{parent.key}")).tools == "all"
    assert env.start(actor=Actor("mcp", human=False, agent="box9/claude-gone")).tools == "all"
    revived_own = env.start(tools="read")  # the agent's own tools, kept by a revive (above)
    assert revived_own.tools == "read"


@pytest.mark.parametrize("said", [None, "1.4", "one", "0.9.9"])
def test_reading_only_is_not_sent_to_a_machine_that_may_drop_it(env, monkeypatch, said) -> None:
    from agentctl_core.hosts import inventory, route

    sent = []
    monkeypatch.setattr(inventory, "own", lambda: "box1")
    monkeypatch.setattr(inventory, "get", lambda host, config=None: SimpleNamespace(mode="node"))
    monkeypatch.setattr(route, "remote", lambda host, op, payload, *a, **k: sent.append(payload))
    monkeypatch.setattr(route.fleet, "interface_of", lambda host: said)
    with pytest.raises(Refused, match="update actl there") as caught:
        route.start(StartSpec(kind="memory", cwd="~", actor=PERSON, host="box2", tools="read"))
    assert caught.value.code == "unsupported" and sent == []
    route.start(StartSpec(kind="memory", cwd="~", actor=PERSON, host="box2"))  # all: as before
    assert sent[0]["spec"]["tools"] == "all"


def test_a_copy_on_another_machine_by_a_reading_agent(env, reader, monkeypatch) -> None:
    from agentctl_core.hosts import inventory, route
    from agentctl_core.model.types import Agent, HandoffSpec

    sent = []
    far = {"tools": "all"}
    monkeypatch.setattr(inventory, "own", lambda: "box1")
    monkeypatch.setattr(inventory, "get", lambda host, config=None: SimpleNamespace(mode="node"))
    found = lambda ref, max_age=None: Agent("claude-far", "box2", "claude", **far)  # noqa: E731
    monkeypatch.setattr(route, "resolve", found)
    monkeypatch.setattr(route, "remote", lambda host, op, payload, *a, **k: sent.append(payload))
    for copy in (
        lambda who: route.duplicate("box2/claude-far", DuplicateSpec(), actor=who),
        lambda who: route.handoff("box2/claude-far", HandoffSpec(), actor=who),
    ):
        far["tools"] = "all"  # also what an older machine's record reads as
        with pytest.raises(Refused, match="reading tools only cannot copy"):
            copy(reader.actor)
        copy(PERSON)  # a person, as before
        far["tools"] = "read"
        copy(reader.actor)
    assert [p["action"] for p in sent] == ["duplicate", "duplicate", "handoff", "handoff"]


def test_nodes_report_their_interface_and_the_poll_keeps_it(env, monkeypatch) -> None:
    from agentctl_core import INTERFACE_VERSION
    from agentctl_core.hosts import fleet, inventory, node, ops

    assert ops._info({})["interface"] == ops._dump({})["interface"] == INTERFACE_VERSION
    conf = inventory.HostConf("box2")
    answer = {"host": "box2", "rev": "r", "records": [], "version": "x", "interface": "1.5"}
    monkeypatch.setattr(node, "call", lambda *a, **k: answer)
    assert fleet._ask(conf, {})["interface"] == "1.5"
    answer.pop("interface")
    assert fleet._ask(conf, {})["interface"] is None
