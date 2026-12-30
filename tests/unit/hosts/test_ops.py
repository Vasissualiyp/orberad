import importlib
import io
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import INTERFACE_VERSION, __version__, agents
from agentctl_core.agents import records, startcap
from agentctl_core.hosts import node, ops, protocol
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import NotFound, RateLimited, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Turn, TurnPage
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

PERSON = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
VIEWER = {**PERSON, "human": False, "role": "viewer"}


def agent(ref: str) -> dict:
    return {**PERSON, "surface": "mcp", "human": False, "agent": ref}


class Harness(InMemoryHarness):
    def transcript(self, rec, cursor=None, limit=40, *, before=None):
        self.asked = (cursor, limit, before)
        return TurnPage((Turn("t1", text="hello"),), cursor="c1")


@pytest.fixture
def world(tmp_path: Path):
    tmux, clock, harness = FakeTmux(), FakeClock(), Harness()
    ctx = make_context(tmp_path, tmux=tmux, clock=clock)
    restore_ctx = records.use(ctx)
    restore_harness = install_harness(harness)

    def start(actor=PERSON, **spec):
        spec = {"kind": "memory", "cwd": str(tmp_path), **spec}
        answer = node.dispatch("start", {"spec": spec, "actor": actor, "from": "box2"})
        return answer["agent"]

    yield SimpleNamespace(ctx=ctx, tmux=tmux, clock=clock, harness=harness, start=start)
    restore_harness()
    restore_ctx()


def act(action: str, ref: str, actor=PERSON, **args):
    payload = {"action": action, "ref": ref, "args": args, "actor": actor, "from": "box2"}
    return node.dispatch("act", payload)


def ask(op: str, actor=PERSON, **payload):
    return node.dispatch(op, {**payload, "actor": actor, "from": "box2"})


def refused(function, *args, **kwargs) -> str:
    with pytest.raises(Refused) as error:
        function(*args, **kwargs)
    return error.value.code


def test_info_lists_ops_and_protocol(world) -> None:
    info = ask("info")
    assert (info["host"], info["protocol"]) == ("box1", 1)
    assert set(ops.BUILTIN) <= set(info["ops"]) and info["ops"] == sorted(info["ops"])
    assert info["python"].count(".") == 2 and isinstance(info["tmux"], bool)
    assert info["tmux_socket"] == str(Paths.from_env().tmux_socket())


def test_dump_sorted_capped_rev_stable(world, monkeypatch) -> None:
    keys = []
    for _ in range(3):
        keys.append(world.start()["key"])
        world.clock.advance(10)
    dump = ask("dump")
    assert [r["key"] for r in dump["records"]] == keys[::-1]
    assert len(dump["rev"]) == 12 and ask("dump")["rev"] == dump["rev"]
    same = {"host": "box1", "rev": dump["rev"], "same": True, "version": __version__}
    same["interface"] = INTERFACE_VERSION
    assert ask("dump", have=dump["rev"]) == same and dump["version"] == __version__
    act("kill", keys[0])
    assert "records" in ask("dump", have=dump["rev"])
    assert [r["key"] for r in ask("dump", dead=False)["records"]] == keys[:0:-1]
    monkeypatch.setattr(ops, "DUMP_MAX", 2)
    assert len(ask("dump")["records"]) == 2


def test_start_uses_payload_actor_and_ignores_host_and_join(world) -> None:
    started = world.start(
        actor=agent("box2/memory-aaaa"),
        host="box9",
        join_project="p-x",
        group="g-x",
        unknown="field",
        actor_is_ignored={"surface": "cli", "human": True},
    )
    assert started["host"] == "box1"
    assert started["spawned_by"] == "box2/memory-aaaa"
    assert refused(world.start, actor=VIEWER) == "viewer"
    assert refused(world.start, cwd=5) == "bad_request"


def test_a_relayed_start_proves_no_person_and_no_plugin(world) -> None:
    """All this machine sees is a command line, `actl node call`: any process can run it."""
    web = {**PERSON, "surface": "web"}
    labels = {"origin": "templates", "refs": {"templates": "t-1"}}
    made = world.start(actor=web, **labels)  # the machine that relays has checked the labels
    assert (made["started_by"], made["refs"]) == ("cli", {"templates": "t-1"})
    plugin = {**PERSON, "surface": "plugin:templates", "human": False}
    assert world.start(actor=plugin)["started_by"] == "cli"
    lead = {**plugin, "agent": "box2/memory-aaaa"}
    assert world.start(actor=lead, **labels)["started_by"] == "agent"
    made = act("duplicate", made["key"], actor=web)["agent"]
    assert (made["started_by"], made["origin"], made["refs"]) == ("cli", "duplicate", {})


@pytest.mark.parametrize("surface", ["cli", "web", "mcp", "plugin:templates"])
def test_an_agent_that_calls_the_node_itself_sets_no_labels(world, tmp_path, surface) -> None:
    def serve(**more) -> dict:
        spec = {"kind": "memory", "cwd": str(tmp_path), **more}
        actor = {**PERSON, "surface": surface}
        payload = {"spec": spec, "actor": actor, "vouched": ["templates"]}
        out, sent = io.BytesIO(), protocol.request("start", payload, sender="box2")
        node.serve(["start"], io.BytesIO(sent), out, inside=lambda: "box1/memory-aaaa")
        return protocol.parse_answer(out.getvalue(), host="box1")["agent"]

    for labels in ({"origin": "templates"}, {"refs": {"templates": "t-1"}}, {"refs": {"a": "b"}}):
        assert refused(serve, **labels) == "inside_agent"
    made = serve()
    assert (made["spawned_by"], made["started_by"]) == ("box1/memory-aaaa", "agent")


def test_a_start_from_another_machine_counts_for_the_calling_agent(world) -> None:
    caller = agent("box2/memory-aaaa")
    for _ in range(startcap.LIMIT):
        world.start(actor=caller)
    with pytest.raises(RateLimited):
        world.start(actor=caller)
    world.start()  # a person is not limited


def test_act_send_kill_set_user_fields(world) -> None:
    key = world.start()["key"]
    sent = act("send", f"box1/{key}", text="hi")["agent"]
    assert sent["state"] == "working" and world.harness.submitted == [(key, "hi")]
    act("send", key, text="typed", enter=False)
    assert world.tmux.sent[-1][1] == "typed"
    assert refused(act, "send", key, text="x", expect_since="earlier") == "stale"
    assert act("set_user_fields", key, fields={"label": "mine"})["agent"]["label"] == "mine"
    assert act("kill", key)["agent"]["state"] == "dead"
    assert refused(act, "send", key, text="x") == "dead"


def test_a_message_as_written_names_the_refs(world, monkeypatch) -> None:
    send = importlib.import_module("agentctl_core.agents.send")
    monkeypatch.setattr(send, "_ref_prefixes", {"job"})
    key = world.start()["key"]
    act("send", key, text="@job:1 and data @job:2", typed="@job:1")
    read = [e for day in world.ctx.journal.days() for _, e in world.ctx.journal.read(day)]
    assert [e.data["refs"] for e in read if e.name == "agent.sent"] == [["job:1"]]


@pytest.mark.parametrize(
    ("action", "args"),
    [
        ("send", {"text": 4}),
        ("send", {"text": "x", "force": "no"}),
        ("set_user_fields", {"fields": ["label"]}),
        ("kill", {"expect_since": 4}),
        ("answer", {}),
        ("explode", {}),
    ],
)
def test_act_refuses_hostile_arguments(world, action, args) -> None:
    key = world.start()["key"]
    assert refused(act, action, key, **args) == "bad_request"


def test_act_refuses_foreign_ref(world) -> None:
    key = world.start()["key"]
    for ref in (f"box2/{key}", "box1/../x", "", "a name"):
        assert refused(act, "kill", ref) == "bad_request"
        assert refused(ask, "peek", ref=ref) == "bad_request"
    with pytest.raises(NotFound):
        act("kill", "memory-000000000000")


def test_viewer_actor_cannot_act(world) -> None:
    key = world.start()["key"]
    for action, args in [("send", {"text": "x"}), ("kill", {}), ("set_user_fields", {})]:
        if args or action == "kill":
            assert refused(act, action, key, actor=VIEWER, **args) == "viewer"
    assert refused(act, "kill", key, actor=None) == "viewer"


def test_kill_by_agent_only_own_worker(world) -> None:
    key = world.start(actor=agent("box2/memory-aaaa"))["key"]
    assert refused(act, "kill", key, actor=agent("box2/memory-bbbb")) == "inside_agent"
    assert refused(act, "kill", key, actor=agent("box1/memory-aaaa")) == "inside_agent"
    assert act("kill", key, actor=agent("box2/memory-aaaa"))["agent"]["state"] == "dead"


def test_peek_and_transcript(world) -> None:
    key = world.start()["key"]
    world.tmux.screen = "a screen"
    pane = ask("peek", ref=key, lines=50, ansi=True, actor=VIEWER)["pane"]
    assert pane["text"] == "a screen" and pane["ansi"]
    assert world.tmux.captures[-1]["lines"] == 50
    page = ask("transcript", ref=key, since="c0", limit=9999, actor=VIEWER)["page"]
    assert page["cursor"] == "c1" and page["turns"][0]["text"] == "hello"
    assert world.harness.asked == ("c0", 200, None)
    assert refused(ask, "transcript", ref=key, limit="all") == "bad_request"


def test_planned_ops_answer_planned(world, monkeypatch) -> None:
    for op in ops.LATER:
        assert refused(ask, op) == "planned"
    key = world.start()["key"]
    for name in ("sessions", "handoff", "handoff_preview", "duplicate", "revive", "set_model"):
        monkeypatch.delattr(agents, name, raising=False)
    assert refused(ask, "sessions") == "planned"
    for action in ("handoff", "handoff_preview", "duplicate", "revive", "set_model"):
        assert refused(act, action, key) == "planned"

    def not_built(*args, **kwargs):
        raise NotImplementedError("planned")

    monkeypatch.setattr(agents, "answer", not_built)
    assert refused(act, "answer", key, answer={"choice": "1"}, expect_since="s") == "planned"


def test_a_bug_is_not_passed_off_as_planned(world, monkeypatch) -> None:
    key = world.start()["key"]
    monkeypatch.setattr(agents, "revive", lambda *a, **k: None.items, raising=False)
    with pytest.raises(AttributeError):
        act("revive", key)


def test_delete_planned_until_agents_delete_exists(world, monkeypatch) -> None:
    key = world.start()["key"]
    monkeypatch.delattr(agents, "delete", raising=False)
    assert refused(act, "delete", key) == "planned"
    asked = []
    monkeypatch.setattr(agents, "delete", lambda ref, actor: asked.append(ref), raising=False)
    assert act("delete", key) == {"agent": None}
    assert asked == [f"box1/{key}"]


def test_lifecycle_actions_pass_their_arguments(world, monkeypatch) -> None:
    key = world.start()["key"]
    asked = []

    def lifecycle(ref, *args, actor, **kwargs):
        asked.append((ref, args, actor.via, kwargs))
        return replace(agents.get(ref), name="new")

    for name in ("revive", "set_model"):
        monkeypatch.setattr(agents, name, lifecycle, raising=False)
    assert act("revive", key, expect_since="s")["agent"]["name"] == "new"
    assert act("set_model", key, model="m1")["agent"]["name"] == "new"
    ref = f"box1/{key}"
    assert asked == [
        (ref, (), "node:box2", {"expect_since": "s"}),
        (ref, ("m1",), "node:box2", {}),
    ]


def test_sweep_runs_the_local_sweep(world, monkeypatch) -> None:
    sweep = pytest.importorskip("agentctl_core.hosts.sweep")
    monkeypatch.setattr(sweep, "local_sweep", lambda payload: {"dry_run": payload["dry_run"]})
    assert ask("sweep", dry_run=False) == {"dry_run": False}
