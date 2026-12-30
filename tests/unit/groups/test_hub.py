"""A machine that is not the hub: the cached copy, queued moves and their replay."""

from __future__ import annotations

import fcntl
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.groups import hub, store
from agentctl_core.hosts import node
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, Agent
from agentctl_core.testing.agents import make_context

PERSON = Actor("web", human=True, via="click")
ONE, TWO = "box1/claude-one", "box1/claude-two"


def _find(ref: str) -> Agent:
    key = ref.rpartition("/")[2]
    return Agent(key, "box1", "claude", cwd="/srv/app")


def _context(directory: Path, clock: FakeClock, host: str, hub_name: str | None):
    home = directory / "actl" / "config"
    home.mkdir(parents=True)
    if hub_name is not None:
        (home / "config.toml").write_text(f"[fleet]\nhub = {json.dumps(hub_name)}\n")
    return replace(make_context(directory, clock=clock), host=host)


class FakeHub:
    """node.call towards box2: the real node ops over a second state directory."""

    def __init__(self, ctx: records.Context) -> None:
        self.ctx = ctx
        self.up = True
        self.calls: list[tuple[str, dict]] = []
        self.answers: list[object] = []  # given instead of the real answer, oldest first

    def __call__(self, host: str, op: str, payload: dict, timeout: float = 20.0) -> dict:
        assert host == "box2" and timeout in (4.0, 8.0)
        self.calls.append((op, payload))
        if self.answers:
            planned = self.answers.pop(0)
            if isinstance(planned, Exception):
                raise planned
            if planned is not None:
                return planned
        if not self.up:
            raise Refused("host_down", "box2 does not answer", host=host, status="timeout")
        sent = json.loads(json.dumps(payload)) | {"from": "box1"}
        restore = records.use(self.ctx)
        try:
            handler = {"groups.view": hub.node_view, "groups.apply": hub.node_apply}[op]
            return handler(sent)
        finally:
            restore()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = FakeClock()
    mine = _context(tmp_path / "client", clock, "box1", "box2")
    theirs = _context(tmp_path / "hub", clock, "box2", "box2")
    fake = FakeHub(theirs)
    restore = records.use(mine)
    monkeypatch.setattr(node, "call", fake)
    monkeypatch.setattr(store, "finder", lambda known=None: _find)

    def on_hub(op: str | None = None, **args: object):
        back = records.use(theirs)
        try:
            return store.apply_local(op, PERSON, None, args) if op else store.view_local()
        finally:
            back()

    def journal(name: str) -> list[dict]:
        lines = []
        for path in sorted(mine.paths.journal_dir.glob("*.jsonl")):
            lines += [json.loads(line) for line in path.read_text().splitlines()]
        return [line["data"] for line in lines if line["name"] == name]

    queue = mine.paths.state_dir / hub.QUEUE
    yield SimpleNamespace(
        ctx=mine, clock=clock, hub=fake, on_hub=on_hub, journal=journal, queue=queue
    )
    restore()


def _groups(env: SimpleNamespace, *names: str) -> list[str]:
    for name in names:
        env.on_hub("new", name=name)
    hub.view()  # fill the cache
    return [f"g-{name}" for name in names]


def _move(gid: str, ref: str = ONE):
    return hub.apply("set", PERSON, None, ids=[ref], group=gid)


def test_local_hub_reads_and_writes_store(tmp_path: Path, monkeypatch) -> None:
    restore = records.use(_context(tmp_path / "own", FakeClock(), "box1", None))
    monkeypatch.setattr(store, "finder", lambda known=None: _find)
    try:
        assert hub.hub() == "box1"
        hub.apply("new", PERSON, None, name="app")
        assert [g.id for g in hub.view().groups] == ["g-app"] and hub.replay() == 0
    finally:
        restore()


def test_bad_hub_name_means_this_machine(tmp_path: Path) -> None:
    ctx = _context(tmp_path / "own", FakeClock(), "box1", "-oProxyCommand=x")
    restore = records.use(ctx)
    try:
        hub._warned.clear()
        assert hub.hub() == "box1" and hub.hub() == "box1"
        lines = next(ctx.paths.journal_dir.glob("*.jsonl")).read_text().splitlines()
        assert [json.loads(line)["name"] for line in lines] == ["group.hub_config"]
    finally:
        restore()


def test_remote_view_cached_30_s_then_refetched(env) -> None:
    env.on_hub("new", name="app")
    assert [g.id for g in hub.view().groups] == ["g-app"]
    env.on_hub("new", name="site")
    env.clock.advance(29)
    assert len(hub.view().groups) == 1 and len(env.hub.calls) == 1
    env.clock.advance(2)
    assert len(hub.view().groups) == 2 and len(env.hub.calls) == 2


def test_remote_down_serves_stale_cache_without_retrying_30_s(env) -> None:
    _groups(env, "app")
    env.hub.up = False
    env.clock.advance(31)
    assert hub.view().stale and len(env.hub.calls) == 2
    env.clock.advance(29)
    assert [g.id for g in hub.view().groups] == ["g-app"] and len(env.hub.calls) == 2
    env.clock.advance(2)
    hub.view()
    assert len(env.hub.calls) == 3


def test_remote_down_without_cache_is_empty_and_stale(env) -> None:
    env.hub.up = False
    registry = hub.view()
    assert registry.stale and registry.groups == () and registry.assign == {}


def test_bad_reply_counts_as_down(env) -> None:
    env.hub.answers = [{"registry": 5}]
    assert hub.view().stale
    assert hub.view().stale and len(env.hub.calls) == 1


def test_odd_gone_ids_from_the_hub_are_not_kept(env) -> None:
    (gid,) = _groups(env, "app")
    back = records.use(env.hub.ctx)
    try:
        answer = hub.node_view({})
    finally:
        back()
    env.hub.answers = [{**answer, "gone": {"g-odd": ["x"], "g-was": gid, "7": 8}}]
    env.clock.advance(31)
    assert hub.view().gone == {"g-was": gid}
    env.hub.up = False
    assert _move("g-was").assign[ONE].group == gid  # followed
    with pytest.raises(NotFound):  # not followed to a list
        _move("g-odd")


def test_a_write_updates_the_cache(env) -> None:
    hub.apply("new", PERSON, None, name="app")
    assert [g.id for g in hub.view().groups] == ["g-app"] and len(env.hub.calls) == 1


def test_set_queued_when_down_and_prediction_stale(env) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    registry = _move(gid, "claude-one")
    assert registry.stale and registry.assign[ONE].group == gid and hub.pending() == 1
    (line,) = env.queue.read_text().splitlines()
    entry = json.loads(line)
    assert entry["op"] == "set" and entry["args"] == {"ids": [ONE], "group": gid}
    assert len(entry["id"]) == 32 and entry["at"] == iso(env.clock.now())
    assert entry["actor"]["surface"] == "web" and env.queue.stat().st_mode & 0o777 == 0o600
    env.clock.advance(31)
    assert ONE not in hub.view().assign  # a prediction is not the cache


def test_structural_op_refused_when_down_with_clear_text(env) -> None:
    _groups(env, "app")
    env.hub.up = False
    with pytest.raises(Refused, match="groups live on box2") as caught:
        hub.apply("new", PERSON, None, name="site")
    assert caught.value.code == "host_down"
    assert caught.value.extra == {"host": "box2", "status": "timeout"}
    assert hub.pending() == 0


def test_refused_prediction_not_queued(env) -> None:
    _groups(env, "app")
    env.hub.up = False
    with pytest.raises(NotFound):
        _move("g-nothing")
    assert hub.pending() == 0


def test_replay_in_order_with_original_at(env) -> None:
    one, two = _groups(env, "one", "two")
    env.hub.up = False
    times = []
    for gid in (one, two):
        env.clock.advance(10)
        times.append(iso(env.clock.now()))
        _move(gid)
    env.clock.advance(3600)
    env.hub.up = True
    env.hub.calls.clear()
    assert hub.replay() == 2 and hub.pending() == 0 and env.queue.read_text() == ""
    assert [payload["at"] for _, payload in env.hub.calls] == times
    assert env.on_hub().assign[ONE].group == two
    assert hub.view().assign[ONE].group == two  # read again at once


def test_view_replays_the_queue(env) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    _move(gid)
    env.clock.advance(31)
    env.hub.up = True
    assert hub.view().assign[ONE].group == gid and hub.pending() == 0


def test_replay_stops_at_first_unreachable_and_keeps_rest(env) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    _move(gid, ONE)
    _move(gid, TWO)
    env.hub.up = True
    env.hub.answers = [None, Refused("host_down", "gone again")]
    assert hub.replay() == 1 and hub.pending() == 1
    assert json.loads(env.queue.read_text())["args"]["ids"] == [TWO]


def test_replay_drops_refused_write(env) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    _move(gid, ONE)
    _move(gid, TWO)
    env.hub.up = True
    env.hub.answers = [NotFound("no agent")]
    assert hub.replay() == 1 and hub.pending() == 0
    (dropped,) = env.journal("group.dropped")
    assert dropped["code"] == "not_found" and len(dropped["id"]) == 32
    assert list(env.on_hub().assign) == [TWO]


def test_resending_a_move_applies_it_once(env) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    _move(gid)
    saved = env.queue.read_text()
    env.hub.up = True
    assert hub.replay() == 1
    env.on_hub("set", ids=[ONE], auto=True)
    env.queue.write_text(saved)  # as after a crash between sending and rewriting
    assert hub.replay() == 1 and ONE not in env.on_hub().assign


def test_replay_tolerates_torn_lines_and_orphaned_claim(env) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    _move(gid)
    with env.queue.open("a") as handle:
        handle.write('[1]\n{"id": "torn')
    (env.ctx.paths.state_dir / hub.CLAIM).write_text("left behind")
    env.hub.up = True
    assert hub.replay() == 1 and hub.pending() == 0
    assert env.journal("group.dropped") == [{"reason": "torn", "lines": 2}]


def test_second_replay_while_claimed_does_nothing(env) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    _move(gid)
    env.hub.up = True
    with (env.ctx.paths.state_dir / hub.CLAIM).open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert hub.replay() == 0 and hub.pending() == 1
    assert hub.replay() == 1


def test_queue_capped(env, monkeypatch: pytest.MonkeyPatch) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    monkeypatch.setattr(hub, "QUEUE_MAX", 3)
    for number in range(5):
        _move(gid, f"box1/claude-{number}")
    ids = [json.loads(line)["args"]["ids"][0] for line in env.queue.read_text().splitlines()]
    assert ids == [f"box1/claude-{n}" for n in (2, 3, 4)]
    assert env.journal("group.dropped") == [{"reason": "full", "lines": 1}] * 2


def test_node_apply_refused_off_hub(env) -> None:
    with pytest.raises(Refused) as caught:
        hub.node_apply({"op": "new", "args": {"name": "x"}, "actor": None})
    assert caught.value.code == "unsupported" and "box2 is" in str(caught.value)


@pytest.mark.parametrize(
    "bad",
    [
        {"at": "yesterday"},
        {"at": 5},
        {"at": "2999-01-01T00:00:00+00:00"},
        {"idem": "short"},
        {"idem": "G" * 32},
        {"args": []},
        {"expect_rev": "1"},
    ],
)
def test_node_apply_checks_at_and_idem(env, bad: dict) -> None:
    actor = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
    payload = {"op": "new", "args": {"name": "x"}, "expect_rev": None, "actor": actor}
    with pytest.raises(Refused) as caught:
        env.hub("box2", "groups.apply", payload | bad, timeout=8.0)
    assert caught.value.code == "bad_request" and env.on_hub().groups == ()


def test_viewer_refused_before_queue(env) -> None:
    (gid,) = _groups(env, "app")
    env.hub.up = False
    env.hub.calls.clear()
    with pytest.raises(Refused) as caught:
        hub.apply("set", replace(PERSON, role="viewer"), None, ids=[ONE], group=gid)
    assert caught.value.code == "viewer" and hub.pending() == 0 and env.hub.calls == []


def test_a_hub_that_cannot_reach_the_sender_groups_its_agents(tmp_path: Path, monkeypatch) -> None:
    clock = FakeClock()
    mine = _context(tmp_path / "client", clock, "box1", "box2")
    theirs = _context(tmp_path / "hub", clock, "box2", "box2")  # box1 is not in its [[hosts]]
    fake = FakeHub(theirs)
    monkeypatch.setattr(node, "call", fake)
    common = "/srv/app/.git"
    mine.store.create(Agent("claude-one", "box1", "claude", cwd="/srv/app"))
    mine.store.create(
        Agent("claude-two", "box1", "claude", cwd="/srv/b", extra={"git_common": common})
    )

    def on_hub():
        back = records.use(theirs)
        try:
            return store.view_local()
        finally:
            back()

    restore = records.use(mine)
    try:
        hub.apply("new", PERSON, None, name="app")
        hub.apply(
            "set", PERSON, None, ids=["claude-one", "claude-two"], group="g-app", remember=True
        )
        members = ["claude-one", "box1/claude-two"]
        hub.apply(
            "project",
            PERSON,
            None,
            action="new",
            name="b",
            group="g-app",
            members=members,
            master="claude-two",
        )
        sent = fake.calls[-1][1]
        assert sent["args"]["members"] == [ONE, TWO] and sent["args"]["master"] == TWO
        assert sent["known"][TWO] == {"cwd": "/srv/b", "git_common": common, "parent": None}
        registry = on_hub()
        assert {registry.assign[ref].group for ref in (ONE, TWO)} == {"g-app"}
        (group,) = registry.groups
        assert {(r["type"], r["value"]) for r in group.rules} == {
            ("cwd_prefix", "/srv/app"),
            ("git_common", common),
        }
        (project,) = registry.projects
        assert (project.members, project.master) == ((ONE, TWO), TWO)
        with pytest.raises(NotFound):  # known to neither machine
            hub.apply("set", PERSON, None, ids=["box1/claude-nobody"], group="g-app")
        fake.up = False  # a move queued meanwhile carries what this machine knows
        hub.apply("set", PERSON, None, ids=["claude-one"], auto=True)
        assert json.loads(env_queue(mine).read_text())["known"][ONE]["cwd"] == "/srv/app"
        fake.up = True
        clock.advance(1)
        assert hub.replay() == 1 and ONE not in on_hub().assign
    finally:
        restore()


def env_queue(ctx: records.Context) -> Path:
    return ctx.paths.state_dir / hub.QUEUE


@pytest.mark.parametrize(
    "known",
    [
        [],
        {"box1": {}},
        {"-x/claude-one": {}},
        {ONE: {"cwd": 7}},
        {ONE: {"cwd": "c" * 401}},
        {ONE: {"parent": "a b"}},
        {f"box1/claude-{n}": {} for n in range(hub.KNOWN_MAX + 1)},
    ],
)
def test_what_the_sender_knows_is_checked(env, known: object) -> None:
    payload = {
        "op": "new",
        "args": {"name": "x"},
        "expect_rev": None,
        "known": known,
        "from": "box1",
    }
    back = records.use(env.hub.ctx)
    try:
        with pytest.raises(Refused) as caught:
            hub.node_apply({**payload, "actor": {"surface": "web", "human": True, "role": "owner"}})
    finally:
        back()
    assert caught.value.code == "bad_request"
