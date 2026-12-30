"""The tools that change something, over a made-up fleet with the real rails."""

import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import groups
from agentctl_core.agents import rails, records
from agentctl_core.hosts import route, sweep
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import NotFound
from agentctl_core.mcp import server, tools, writes
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Actor, Agent, Mark, Registry, StartSpec
from agentctl_core.testing.agents import make_context

ME = "box1/fake-me"


def _agent(key: str, **fields) -> Agent:
    return Agent(key=key, host="box1", kind="fake", state_since="s1", cwd="/srv/app", **fields)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = FakeClock()
    context = make_context(tmp_path, clock=clock)
    restore = records.use(context)
    agents = [
        _agent("fake-me"),
        _agent("fake-mine", spawned_by=ME),
        _agent("fake-other", spawned_by="box1/fake-x"),
        _agent("fake-sub", parent="fake-other"),
        _agent("fake-asking", state="needs_permission"),
    ]
    held = {f"box1/{a.key}": a for a in agents}
    done = SimpleNamespace(sent=[], killed=[], started=[], applied=[], swept=[])

    def resolve(text: str) -> Agent:
        for ref, agent in held.items():
            if text in (ref, agent.key):
                return agent
        raise NotFound(f"no agent {text!r}")

    def send(ref, text, *, actor, **more):
        rails.check(actor, "send", held[ref])
        done.sent.append((ref, text))
        return held[ref]

    def kill(ref, *, actor, expect_since=None):
        rails.check(actor, "kill", held[ref])
        done.killed.append(ref)
        return dataclasses.replace(held[ref], state="dead")

    def set_user_fields(ref, fields, *, actor):
        rails.check(actor, next(iter(fields)), held[ref])
        mark = fields.get("mark")
        held[ref] = dataclasses.replace(
            held[ref],
            name=fields.get("name", held[ref].name),
            mark=Mark(mark, "t", "idle", "s1") if mark else None,
        )
        return held[ref]

    def start(spec: StartSpec):
        done.started.append(spec)
        agent = _agent("fake-new", name=spec.name)
        error = {"code": "busy", "text": "full"} if spec.join_project == "full" else None
        return SimpleNamespace(agent=agent, group="g-app", project=None, join_error=error)

    def apply(op, actor, expect_rev, **args):
        done.applied.append((op, actor.agent, expect_rev, args))
        return Registry(rev=5, projects_rev=2)

    def sweeping(**kwargs):
        done.swept.append(kwargs)
        return sweep.SweepResult(kwargs["dry_run"])

    monkeypatch.setattr(route, "resolve", resolve)
    monkeypatch.setattr(route, "send", send)
    monkeypatch.setattr(route, "kill", kill)
    monkeypatch.setattr(route, "set_user_fields", set_user_fields)
    monkeypatch.setattr(groups, "start", start)
    monkeypatch.setattr(groups, "apply", apply)
    monkeypatch.setattr(sweep, "sweep", sweeping)
    me = Caller(Actor("mcp", agent=ME), ME, held[ME])
    nobody = Caller(Actor("mcp", agent="unknown"), None, None)

    def call(name: str, args: dict, who: Caller = me):
        one = server.Server(tools.CORE, lambda: who)
        params = {"name": name, "arguments": args}
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        result = one.handle(message)["result"]
        return result["isError"], json.loads(result["content"][0]["text"])

    def refused(name: str, args: dict, who: Caller = me) -> str:
        failed, body = call(name, args, who)
        assert failed, body
        return body["code"]

    def ok(name: str, args: dict, who: Caller = me) -> dict:
        failed, body = call(name, args, who)
        assert not failed, body
        return body

    yield SimpleNamespace(
        agents=held,
        done=done,
        clock=clock,
        context=context,
        me=me,
        nobody=nobody,
        call=call,
        ok=ok,
        refused=refused,
    )
    restore()


def test_send_stamps_and_refuses_self_subagent_permission(world) -> None:
    body = world.ok("fleet_send", {"ref": "fake-other", "text": "hello"})
    assert body == {"ref": "box1/fake-other", "state": "idle"}
    assert world.done.sent == [("box1/fake-other", f"[actl-message from={ME} hop=1/3]\nhello")]
    say = {"text": "hi"}
    assert world.refused("fleet_send", {"ref": "fake-me", **say}) == "bad_request"
    assert world.refused("fleet_send", {"ref": "fake-sub", **say}) == "subagent"
    assert world.refused("fleet_send", {"ref": "fake-asking", **say}) == "permission_pending"
    long = {"ref": "fake-other", "text": "x" * 4001}
    assert world.refused("fleet_send", long) == "bad_request"
    assert world.refused("fleet_send", {"ref": "fake-other", "text": "\x00"}) == "bad_request"
    assert len(world.done.sent) == 1


def test_send_rates_and_hop_limit(world) -> None:
    args = {"ref": "fake-other", "text": "hi"}
    for _ in range(6):
        world.ok("fleet_send", args)
    failed, body = world.call("fleet_send", args)
    assert failed and body["code"] == "rate" and body["retry_after"] > 0
    told = "[actl-message from=box1/fake-x hop=3/3]\ngo"
    record = dataclasses.replace(world.me.record, last_prompt=told)
    deep = Caller(world.me.actor, ME, record)
    assert world.refused("fleet_send", {"ref": "fake-mine", "text": "hi"}, deep) == "hop_limit"


def test_unknown_caller_may_send_stamped_unknown(world) -> None:
    world.ok("fleet_send", {"ref": "fake-other", "text": "hi"}, world.nobody)
    assert world.done.sent[0][1] == "[actl-message from=unknown hop=1/3]\nhi"


def test_spawn_defaults_and_join_result(world) -> None:
    body = world.ok("fleet_spawn", {"prompt": "go"})
    empty = {"name": None, "project": None, "join_error": None}
    assert body == {"ref": "box1/fake-new", "host": "box1", "group": "g-app", **empty}
    spec = world.done.started[0]
    assert (spec.kind, spec.cwd, spec.prompt, spec.origin) == ("fake", "/srv/app", "go", "mcp")
    assert spec.actor == world.me.actor and spec.host is None and spec.join_project is None
    more = {"prompt": "go", "cwd": "/srv/x", "kind": "claude", "host": "box2", "name": "n"}
    body = world.ok("fleet_spawn", {**more, "model": "m", "join_project": "full"})
    assert body["join_error"] == {"code": "busy", "text": "full"} and body["name"] == "n"
    spec = world.done.started[1]
    assert (spec.host, spec.model, spec.kind, spec.join_project) == ("box2", "m", "claude", "full")
    assert world.refused("fleet_spawn", {"prompt": "go"}, world.nobody) == "bad_request"
    world.ok("fleet_spawn", {"prompt": "go", "cwd": "/srv"}, world.nobody)
    assert world.done.started[-1].kind == "claude"


def test_spawn_into_a_group_needs_the_field(world) -> None:
    args = {"prompt": "go", "group": "app"}
    if "group" in {f.name for f in dataclasses.fields(StartSpec)}:
        world.ok("fleet_spawn", args)
        assert world.done.started[0].group == "app"
    else:
        assert world.refused("fleet_spawn", args) == "planned"


def test_spawn_daily_cap(world, monkeypatch: pytest.MonkeyPatch) -> None:
    for _ in range(20):
        world.ok("fleet_spawn", {"prompt": "go"})
    monkeypatch.setattr(world.context.config, "get", lambda key, default=None: 2)
    world.ok("fleet_spawn", {"prompt": "go"})
    world.ok("fleet_spawn", {"prompt": "go"})
    assert world.refused("fleet_spawn", {"prompt": "go"}) == "rate"
    monkeypatch.setattr(world.context.config, "get", lambda key, default=None: "two")
    assert world.refused("fleet_spawn", {"prompt": "go"}) == "bad_request"


def test_duplicate_and_handoff_route_the_spec(world, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []

    def run(ref, spec, *, actor):
        asked.append((ref, spec, actor))
        return _agent("fake-new")

    monkeypatch.setattr(route, "duplicate", run, raising=False)
    monkeypatch.setattr(route, "handoff", run, raising=False)
    world.ok("fleet_duplicate", {"ref": "fake-other", "prompt": "p"})
    body = world.ok("fleet_handoff", {"ref": "fake-other", "prompt": "n"})
    assert body["ref"] == "box1/fake-new"
    assert [asked[0][1].prompt, asked[1][1].note] == ["p", "n"]


def test_kill_only_own_workers_and_needs_identity(world) -> None:
    body = world.ok("fleet_kill", {"ref": "fake-mine"})
    assert body == {"ref": "box1/fake-mine", "state": "dead"}
    assert world.refused("fleet_kill", {"ref": "fake-other"}) == "inside_agent"
    assert world.refused("fleet_kill", {"ref": "fake-me"}) == "bad_request"
    assert world.refused("fleet_kill", {"ref": "fake-mine"}, world.nobody) == "not_yours"
    assert world.done.killed == ["box1/fake-mine"]


def test_kill_rate(world) -> None:
    for _ in range(10):
        world.ok("fleet_kill", {"ref": "fake-mine"})
    assert world.refused("fleet_kill", {"ref": "fake-mine"}) == "rate"


def test_cleanup_dry_run_first_confirm_own_only(world) -> None:
    assert world.ok("fleet_cleanup", {})["dry_run"] is True
    assert world.done.swept[0] == {
        "actor": world.me.actor,
        "dry_run": True,
        "limit": 60,
        "hosts": None,
        "only_spawned_by": ME,
    }
    assert world.refused("fleet_cleanup", {"dry_run": False}) == "confirm_required"
    real = {"dry_run": False, "confirm": True, "host": "box2", "limit": 5}
    assert world.ok("fleet_cleanup", real)["dry_run"] is False
    assert world.done.swept[1]["hosts"] == ["box2"] and world.done.swept[1]["limit"] == 5
    assert world.ok("fleet_cleanup", real, world.nobody)["dry_run"] is True
    world.ok("fleet_cleanup", real)
    world.ok("fleet_cleanup", real)
    assert world.refused("fleet_cleanup", real) == "rate"
    world.ok("fleet_cleanup", {})  # looking is not counted


def test_group_merge_rm_need_confirm_and_rate(world) -> None:
    move = {"op": "set", "args": {"ids": [ME], "group": "g-app"}, "expect_rev": 4}
    assert world.ok("fleet_group", move) == {"rev": 5, "projects_rev": 2}
    assert world.done.applied[0] == ("set", ME, 4, {"ids": [ME], "group": "g-app"})
    for op in ("merge", "rm"):
        assert world.refused("fleet_group", {"op": op, "args": {}}) == "confirm_required"
    world.ok("fleet_group", {"op": "rm", "args": {"group": "g-app"}, "confirm": True})
    assert world.done.applied[1][3] == {"group": "g-app", "yes": True}
    for _ in range(38):
        world.ok("fleet_group", move)
    assert world.refused("fleet_group", move) == "rate"


@pytest.mark.parametrize("key", writes.RESERVED)
def test_group_args_may_not_set_source(world, key: str) -> None:
    assert world.refused("fleet_group", {"op": "set", "args": {key: "x"}}) == "bad_request"
    assert world.done.applied == []


def test_rename_self_or_worker_only_and_rate(world) -> None:
    assert world.ok("fleet_rename", {"name": "lead"}) == {"ref": ME, "name": "lead"}
    assert world.ok("fleet_rename", {"ref": "fake-mine", "name": None})["name"] is None
    assert world.refused("fleet_rename", {"ref": "fake-other", "name": "x"}) == "not_yours"
    assert world.refused("fleet_rename", {"name": "x"}, world.nobody) == "not_yours"
    stranger = {"ref": "fake-other", "name": "x"}
    assert world.refused("fleet_rename", stranger, world.nobody) == "not_yours"
    for _ in range(8):
        world.ok("fleet_rename", {"name": "lead"})
    assert world.refused("fleet_rename", {"name": "lead"}) == "rate"


def test_mark_self_or_worker(world) -> None:
    assert world.ok("fleet_mark", {"state": "done"}) == {"ref": ME, "mark": "done"}
    body = world.ok("fleet_mark", {"ref": "fake-mine", "state": None})
    assert body == {"ref": "box1/fake-mine", "mark": None}
    assert world.refused("fleet_mark", {"ref": "fake-other", "state": "done"}) == "not_yours"
    assert world.refused("fleet_mark", {"state": "gone"}) == "bad_request"
    assert world.refused("fleet_mark", {}) == "bad_request"
