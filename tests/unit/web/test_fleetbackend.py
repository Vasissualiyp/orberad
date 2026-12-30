"""The backend over every machine: this one with the in-memory harness and tmux, box2 as the
fleet's cache of it, and `hosts.route` replaced where a call would cross."""

import importlib.util
import sys
import threading
from types import SimpleNamespace

import pytest

from agentctl_core import groups
from agentctl_core.agents import records
from agentctl_core.groups import lineage
from agentctl_core.hosts import node, route
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model import types as t
from agentctl_core.model.codec import to_dict
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context
from agentctl_core.web import fleetbackend
from agentctl_core.web import remote as remote_web
from agentctl_core.web.fleetbackend import FleetBackend, RealFleetBackend

WEB = t.Actor("web", human=True, device="d1", via="click")
FAR = 1e12  # a next poll that never comes
REMOTE = "box2/fake-one"
CONFIG = """
[[hosts]]
name = "box2"
[[hosts]]
name = "box3"
mode = "off"
[[hosts]]
name = "box4"
mode = "agentless"
"""


def remote(key: str = "fake-one", state: str = "done", rev: int = 1, **more) -> t.Agent:
    since = "2026-01-01T00:00:00+00:00"
    more.setdefault("cwd", "/srv/app")
    return t.Agent(key, "box2", "fake", state=state, state_since=since, rev=rev, **more)


class World:
    def __init__(self, ctx, backend, bus, clock, tmp_path) -> None:
        self.ctx, self.backend, self.bus, self.clock = ctx, backend, bus, clock
        self.cwd = str(tmp_path)
        self.events: list = []
        self.journal: list = []
        self.calls: list = []
        bus.subscribe("*", self.events.append)

    def box2(self, *recs: t.Agent, status: str | None = "ok", error: str | None = None) -> None:
        """What the fleet last heard of box2; status None: it has not answered yet."""
        now = self.clock.now()
        data = {"records": to_dict(list(recs)), "next_try": FAR}
        if status:
            data |= {"status": status, "error": error}
            data["polled_at"] = data["asked_at"] = now if status == "ok" else 0.0
        JsonStore(self.ctx.paths.cache_dir / "fleet" / "box2.json").write(data)

    def fake(self, monkeypatch, name: str, result=None) -> None:
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if isinstance(result, Exception):
                raise result
            return result(*args, **kwargs) if callable(result) else result

        monkeypatch.setattr(route, name, call, raising=False)

    def start(self) -> t.Card:
        return self.backend.start(t.StartSpec("memory", self.cwd, WEB))

    def drain(self) -> None:
        self.bus.drain()

    def changed(self) -> list:
        self.drain()
        return [e for e in self.events if e.name == "agent.changed" and e.data.get("remote")]


@pytest.fixture
def world(tmp_path, monkeypatch):
    config = tmp_path / "actl" / "config"
    config.mkdir(parents=True)
    (config / "config.toml").write_text(CONFIG)
    clock = FakeClock()
    ctx = make_context(tmp_path, tmux=FakeTmux(), clock=clock)
    undo = [records.use(ctx), install_harness(InMemoryHarness())]
    monkeypatch.setattr(node, "call", lambda *a, **k: pytest.fail(f"a call crossed: {a}"))
    bus = Bus()
    out = World(ctx, FleetBackend(bus), bus, clock, tmp_path)
    write = ctx.journal.append
    monkeypatch.setattr(ctx.journal, "append", lambda e: (out.journal.append(e), write(e))[1])
    out.box2()
    yield out
    bus.close()
    for fn in reversed(undo):
        fn()


def host_events(world) -> list[tuple[str, str]]:
    return [(e.name, e.data["host"]) for e in world.journal if e.name.startswith("host.")]


def group(world, name: str = "lab") -> str:
    reg = world.backend.group_op("new", {"name": name}, WEB, None)
    return next(g.id for g in reg.groups if g.name == name)


def test_rev_moves_with_registry_revisions(world):
    gid = group(world)
    before = world.backend.fleet()
    assert world.backend.fleet().rev == before.rev
    world.backend.group_op("layout", {"layouts": {gid: {"x": 1, "y": 2}}}, WEB, None)
    after = world.backend.fleet()
    assert after.rev > before.rev and after.layout[gid].x == 1


def test_rev_does_not_move_with_time(world):
    world.box2(remote())
    before = world.backend.fleet(all=True)
    world.clock.advance(30)
    after = world.backend.fleet(all=True)
    assert after.rev == before.rev and after.ts != before.ts
    ages = [r.age_s for r in after.hosts if r.name == "box2"]
    assert ages == [30.0]


def test_fleet_counts_what_it_leaves_out_and_adds_card_fields(world):
    world.box2(
        remote(),
        remote("fake-sub", parent="fake-one"),
        remote("fake-two", dismissed_since="2026-01-01T00:00:00+00:00"),
    )
    world.backend.card_fields = SimpleNamespace(of=lambda rec: {"demo": rec.key})
    fleet = world.backend.fleet()
    assert (
        fleet.hidden_count == 1
        and fleet.dismissed_count == 1
        and fleet.epoch == world.backend.epoch
    )
    assert {c.key: c.x["demo"] for c in fleet.cards} == {
        "fake-one": "fake-one",
        "fake-two": "fake-two",
    }
    assert len(world.backend.fleet(all=True).cards) == 3
    assert [r.name for r in world.backend.hosts()] == ["box1", "box2", "box3", "box4"]


def test_host_events_journaled_on_change_only(world):
    world.box2()
    world.backend.fleet()
    world.backend.fleet()
    assert host_events(world) == []
    world.box2(status="unreachable", error="box2 does not answer")
    world.backend.fleet()
    world.backend.fleet()
    assert host_events(world) == [("host.down", "box2")]
    down = next(e for e in world.journal if e.name == "host.down")
    assert down.data["status"] == "unreachable" and down.data["error"] == "box2 does not answer"
    world.box2()
    world.backend.fleet()
    assert host_events(world)[1:] == [("host.up", "box2")]


def test_a_machine_that_has_not_answered_yet_is_neither_up_nor_down(world):
    world.box2(status=None)
    assert not next(r for r in world.backend.fleet().hosts if r.name == "box2").up
    world.box2()
    world.backend.fleet()
    assert host_events(world) == []
    world.box2(status="timeout", error="box2 does not answer")
    world.backend.fleet()
    assert host_events(world) == [("host.down", "box2")]


def test_dead_master_cleared_in_the_view(world):
    local = world.start()
    world.box2(remote())
    gid = group(world)
    args = {
        "action": "new",
        "name": "crew",
        "group": gid,
        "members": [local.ref, REMOTE],
        "master": REMOTE,
    }
    world.backend.group_op("project", args, WEB, None)
    assert world.backend.fleet().projects[0].master == REMOTE
    world.box2(status="timeout", error="x")  # nothing is concluded from a machine that is down
    assert world.backend.fleet().projects[0].master == REMOTE
    world.box2(remote(state="dead", rev=2))
    assert world.backend.fleet().projects[0].master is None
    world.box2()  # gone from a machine that answered
    assert world.backend.fleet().projects[0].master is None
    assert world.backend.groups().projects[0].master == REMOTE  # gc stores it, not the view


def test_group_op_publishes_group_changed(world):
    reg = world.backend.group_op("new", {"name": "lab"}, WEB, None)
    world.drain()
    event = next(e for e in world.events if e.name == "group.changed")
    assert event.data == {"op": "new", "rev": reg.rev, "projects_rev": 0, "layout_rev": 0}
    for name in ("actor", "op", "expect_rev"):
        with pytest.raises(Refused) as refused:
            world.backend.group_op("new", {"name": "x", name: 1}, WEB, None)
        assert refused.value.code == "bad_request"


def test_a_group_op_shows_on_the_next_card(world):
    card = world.start()
    world.backend.fleet()
    gid = group(world)
    world.backend.group_op("set", {"ids": [card.ref], "group": gid}, WEB, None)
    assert world.backend.agent(card.ref).card.group_id == gid
    assert world.backend.act(card.ref, "pin", {"pinned": True}, WEB)["card"].group_id == gid
    assert world.changed() == []  # the journal tells of this machine's agents


def test_start_carries_join_error_and_group(world, monkeypatch):
    error = {"code": "not_found", "text": "no project"}
    result = groups.StartResult(remote(), "g-lab", "p-crew", error)
    monkeypatch.setattr(fleetbackend.groups, "start", lambda spec: result)
    card = world.backend.start(t.StartSpec("fake", "~", WEB, host="box2"))
    assert (card.ref, card.group_id, card.project_id) == (REMOTE, "g-lab", "p-crew")
    assert card.x["join_error"] == error
    assert [e.scope for e in world.changed()] == [REMOTE]
    monkeypatch.setattr(fleetbackend.groups, "start", lambda spec: groups.StartResult(remote()))
    assert "join_error" not in world.backend.start(t.StartSpec("fake", "~", WEB)).x


SINCE = "2026-01-01T00:00:00+00:00"
STATE = {"expect_since": SINCE}
ACTS = [
    (
        "send",
        {"text": "hi", "attachments": [{"rel": "a"}], **STATE},
        "send",
        ("hi",),
        {"expect_since": SINCE, "attachments": [{"rel": "a"}]},
        "sent",
    ),
    ("kill", STATE, "kill", (), STATE, "killed"),
    ("seen", STATE, "set_user_fields", ({"seen_at": True},), {}, "seen"),
    ("mark", {"state": "done"}, "set_user_fields", ({"mark": "done"},), {}, None),
    ("pin", {"pinned": True}, "set_user_fields", ({"pinned": True},), {}, None),
    ("label", {"label": "a"}, "set_user_fields", ({"label": "a"},), {}, None),
    ("name", {"name": None}, "set_user_fields", ({"name": None},), {}, None),
    ("dismiss", {}, "set_user_fields", ({"dismissed": True},), {}, None),
    ("undismiss", {}, "set_user_fields", ({"dismissed": None},), {}, None),
    (
        "answer",
        {"choice": 2, "label": "Yes", **STATE},
        "answer",
        (t.Answer(choice="2", label="Yes"),),
        STATE,
        "answered",
    ),
    ("model", {"model": "fake-1"}, "set_model", ("fake-1",), {}, None),
    ("continue", {}, "continue_one", (), {}, None),
]


def test_the_other_machine_is_told_what_was_written(world, monkeypatch):
    world.box2(remote())
    world.fake(monkeypatch, "send", remote(rev=2))
    told = []
    monkeypatch.setattr(
        world.backend.refs, "expand", lambda text, to: told.append(to) or (f"{text} +data", {})
    )
    world.backend.act(REMOTE, "send", {"text": "@job:1", "typed": "forged"}, t.Actor("web"))
    assert told == [{"ref": REMOTE, "host": "box2"}]
    assert world.calls == [
        (
            "send",
            (REMOTE, "@job:1 +data"),
            {"actor": t.Actor("web"), "typed": "@job:1", "expect_since": None, "attachments": None},
        )
    ]


@pytest.mark.parametrize(("action", "args", "name", "given", "keywords", "flag"), ACTS)
def test_remote_act_table(world, monkeypatch, action, args, name, given, keywords, flag):
    world.box2(remote())
    world.fake(monkeypatch, name, remote(rev=2))
    out = world.backend.act(REMOTE, action, args, WEB)
    assert out["card"].ref == REMOTE and set(out) == {"card", *([flag] if flag else [])}
    assert world.calls == [(name, (REMOTE, *given), {"actor": WEB, **keywords})]
    events = world.changed()
    assert [(e.scope, e.data) for e in events] == [
        (REMOTE, {"key": "fake-one", "host": "box2", "remote": True})
    ]


@pytest.mark.parametrize(
    ("action", "args", "code"),
    [
        ("send", {}, "bad_request"),
        ("send", {"text": 1}, "bad_request"),
        ("mark", {}, "bad_request"),
        ("pin", {}, "bad_request"),
        ("answer", {}, "bad_request"),
        ("answer", {"expect_since": SINCE, "parts": "x"}, "bad_request"),
        ("model", {}, "bad_request"),
        ("model", {"model": "m", "expect_since": "old"}, "stale"),
        ("dismiss", {"expect_since": "old"}, "stale"),
        ("dance", {}, "bad_request"),
        ("kill", {"confirm_sid": "wrong"}, "confirm_required"),
    ],
)
def test_remote_act_refusals(world, action, args, code):
    world.box2(remote())
    with pytest.raises(Refused) as refused:
        world.backend.act(REMOTE, action, args, WEB)
    assert refused.value.code == code
    assert world.changed() == []


def test_remote_kill_of_a_working_agent_needs_its_name(world, monkeypatch):
    world.box2(remote(state="working"))
    world.fake(monkeypatch, "kill", remote(state="dead", rev=2))
    with pytest.raises(Refused) as refused:
        world.backend.act(REMOTE, "kill", {}, WEB)
    assert refused.value.code == "confirm_required" and world.calls == []
    sid = world.backend.agent(REMOTE).card.sid
    assert world.backend.act(REMOTE, "kill", {"confirm_sid": sid}, WEB)["killed"]


def test_remote_seen_of_an_agent_that_moved_on(world):
    world.box2(remote())
    out = world.backend.act(REMOTE, "seen", {"expect_since": "old"}, WEB)
    assert (out["seen"], out["why"]) == (False, "the agent has moved on")


def test_remote_changes_are_published_from_the_fleet(world):
    world.box2(remote())
    world.backend.fleet()
    world.backend.fleet()
    assert world.changed() == []  # the first look and an unchanged one say nothing
    world.box2(remote(rev=2), remote("fake-two"))
    world.backend.fleet()
    assert sorted(e.scope for e in world.changed()) == [REMOTE, "box2/fake-two"]
    world.events.clear()
    world.box2(remote(rev=2))
    world.backend.fleet()
    [gone] = world.changed()
    assert (gone.scope, gone.data["removed"]) == ("box2/fake-two", True)


def page(since=None, cursor="c1", **more):
    return t.TurnPage((), cursor=cursor, kind="fake", key="fake-one", **more)


def transcripts(world) -> list:
    return [kwargs["since"] for name, _, kwargs in world.calls if name == "transcript"]


def poll(world, since="c1"):
    return world.backend.transcript(REMOTE, since=since)


def test_remote_transcript_poll_is_gated(world, monkeypatch):
    world.box2(remote())
    world.fake(monkeypatch, "transcript", page())
    world.backend.transcript(REMOTE)  # an opening is always asked
    assert poll(world).cursor == "c1" and poll(world).cursor == "c1"
    assert transcripts(world) == [None, "c1"]  # idle and unchanged: asked once
    world.clock.advance(60)
    poll(world)
    assert len(transcripts(world)) == 2
    poll(world, "older")  # a reader that is behind is answered
    assert transcripts(world)[2:] == ["older"]
    world.calls.clear()
    world.box2(remote(state="working", rev=2))
    world.clock.advance(2)
    poll(world)
    poll(world)
    assert len(transcripts(world)) == 1  # the record changed
    world.clock.advance(2.9)
    poll(world)
    assert len(transcripts(world)) == 1
    world.clock.advance(0.2)
    poll(world)
    assert len(transcripts(world)) == 2  # working: once in 3 s


def test_remote_transcript_with_more_to_come_is_asked_at_once(world, monkeypatch):
    world.box2(remote())
    world.fake(monkeypatch, "transcript", page(cursor="c2", more=True))
    poll(world)
    poll(world, "c2")
    assert transcripts(world) == ["c1", "c2"]


def test_a_down_machine_keeps_a_poll_quiet(world, monkeypatch):
    world.box2(remote())
    down = Refused("host_down", "box2 does not answer", host="box2", status="timeout")
    world.fake(monkeypatch, "transcript", down)
    assert poll(world).turns == () and poll(world).cursor == "c1"
    assert len(transcripts(world)) == 1
    world.clock.advance(3.1)
    poll(world)
    assert len(transcripts(world)) == 2
    with pytest.raises(Refused):  # an opening says why there is nothing
        world.backend.transcript(REMOTE)


def test_the_marks_of_old_conversations_are_dropped(world, monkeypatch):
    monkeypatch.setattr(remote_web, "MARKS_MAX", 2)
    world.box2(*[remote(f"fake-{n}") for n in "abc"])
    world.fake(monkeypatch, "transcript", page())
    for n in "abca":
        world.backend.transcript(f"box2/fake-{n}", since="c1")
    assert len(transcripts(world)) == 4


@pytest.fixture
def limits(monkeypatch):
    """The limit of what crosses, from the node's side; stood in while that is not there."""
    if importlib.util.find_spec("agentctl_core.hosts.webops") is None:
        text = "files for an agent on another machine can be at most 2.5 MB for now"
        stub = SimpleNamespace(REMOTE_UPLOAD_MAX=2_500_000, UPLOAD_TOO_BIG=text)
        monkeypatch.setitem(sys.modules, "agentctl_core.hosts.webops", stub)


def upload(world, chunks, length):
    return world.backend.upload(REMOTE, "a.bin", iter(chunks), length, None, WEB)


def test_remote_upload_over_the_limit_refused(world, monkeypatch, limits):
    world.box2(remote())
    world.fake(monkeypatch, "upload", "sent")
    big = [b"x" * 1_000_000] * 3
    for length in (3_000_000, 10):  # said or not
        with pytest.raises(Refused, match=r"at most 2\.5 MB"):
            upload(world, big, length)
    with pytest.raises(Refused, match="cut short"):
        upload(world, [b"ab"], 5)
    assert world.calls == [] and world.changed() == []
    assert upload(world, [b"ab", b"c"], 3) == "sent"
    assert world.calls == [("upload", (REMOTE, "a.bin", b"abc"), {"batch": None, "actor": WEB})]


def test_search_scopes(world, monkeypatch):
    local = world.start()
    world.box2(remote(), remote("fake-two", cwd="/srv/other"))  # not beside the one moved
    world.fake(monkeypatch, "search", t.SearchResult(partial=True))
    gid = group(world)
    world.backend.group_op("set", {"ids": [local.ref, REMOTE], "group": gid}, WEB, None)
    for scope in (None, "host:box2", f"group:{gid}", REMOTE):
        assert world.backend.search("word", scope=scope, limit=5).partial
    given = [kwargs for _, _, kwargs in world.calls]
    assert given[0] == {"limit": 5}
    assert given[1] == {"hosts": ["box2"], "limit": 5}
    assert sorted(given[2]["refs"]) == sorted([local.ref, REMOTE])
    assert given[3] == {"refs": [REMOTE], "limit": 5}
    world.calls.clear()
    assert world.backend.search("word", scope="group:g-none") == t.SearchResult()
    assert world.calls == []
    with pytest.raises(NotFound):
        world.backend.search("word", scope="box2/nobody-here")


def test_start_options_lists_every_machine_that_can_start(world, monkeypatch):
    local = world.backend.start_options()
    assert [h.name for h in local.hosts] == ["box1", "box2"] and local.hosts[0].local
    other = t.StartOptions((t.HostRef("box2", local=True),), (), next_session="s")
    world.fake(monkeypatch, "start_options", other)
    theirs = world.backend.start_options(host="box2", kind="fake")
    assert theirs.next_session == "s" and theirs.hosts == local.hosts
    assert world.calls == [("start_options", ("box2",), {"kind": "fake"})]


def test_reads_of_another_machine_go_through_route(world, monkeypatch):
    world.box2(remote())
    listing = t.DirListing("~", "", (), True)
    world.fake(monkeypatch, "complete_dir", listing)
    world.fake(monkeypatch, "models", (t.ModelInfo("m"),))
    world.fake(monkeypatch, "sessions", t.SessionList())
    world.fake(monkeypatch, "outbox_list", (t.OutboxFile("a", 1, 0.0),))
    world.fake(monkeypatch, "outbox_open", b"abc")
    world.fake(monkeypatch, "peek", t.PaneText("screen"))
    world.fake(monkeypatch, "tool_output", {"text": "o", "bytes": 1, "truncated": False})
    world.fake(monkeypatch, "handoff_preview", "preview")
    backend = world.backend
    assert backend.complete_dir(host="box2", path="~/") == listing
    assert backend.models(kind="fake", host="box2")[0].id == "m"
    assert backend.sessions(host="box2", query="q") == t.SessionList()
    assert backend.outbox(REMOTE)[0].name == "a"
    chunks, size = backend.outbox_open(REMOTE, "a")
    assert (b"".join(chunks), size) == (b"abc", 3)
    assert backend.screen(REMOTE, lines=9, fit=(80, 24)).text == "screen"
    assert backend.tool_output(REMOTE, "t1").text == "o"
    assert backend.handoff_preview(REMOTE, t.HandoffSpec(), WEB) == "preview"
    assert world.calls[5][2] == {
        "actor": fleetbackend.WEB,
        "lines": 9,
        "ansi": True,
        "fit": (80, 24),
    }
    assert backend.agent(REMOTE).record["key"] == "fake-one"
    world.fake(monkeypatch, "tool_output", {"text": 1})
    with pytest.raises(Refused) as garbled:
        backend.tool_output(REMOTE, "t1")
    assert garbled.value.extra["status"] == "garbled"


def test_lifecycle_goes_through_lineage_and_tells_the_streams(world, monkeypatch):
    world.box2(remote())
    lineage = fleetbackend.lineage
    done = []

    def fake(name, result):
        def call(*args, **kwargs):
            done.append((name, args[0]))
            return result

        monkeypatch.setattr(lineage, name, call)

    fake("handoff", remote("fake-new"))
    fake("duplicate", remote("fake-copy"))
    fake("delete", REMOTE)
    results = (t.DeleteResult(REMOTE, True, deleted=True),)
    fake("delete_dead", results)
    world.fake(monkeypatch, "get", remote())
    world.fake(monkeypatch, "revive", remote(rev=3))
    backend = world.backend
    out = backend.handoff(REMOTE, t.HandoffSpec(), WEB)
    assert (out["card"].key, out["from"].ref) == ("fake-new", REMOTE)
    assert backend.duplicate(REMOTE, t.DuplicateSpec(), WEB).key == "fake-copy"
    assert backend.revive(REMOTE, None, WEB).ref == REMOTE
    assert backend.delete(REMOTE, None, WEB) == REMOTE
    assert backend.delete_dead((REMOTE,), WEB) == results
    assert [e.scope for e in world.changed()] == [REMOTE] * 5
    world.events.clear()
    assert backend.delete_dead((REMOTE,), WEB, dry_run=True) == results
    assert world.changed() == []
    assert [name for name, _ in done] == [
        "handoff",
        "duplicate",
        "delete",
        "delete_dead",
        "delete_dead",
    ]


def test_a_handoff_tells_what_it_left_of_the_source(world, monkeypatch):
    world.box2(remote())
    monkeypatch.setattr(lineage, "handoff", lambda *a, **k: remote("fake-new"))
    asked = []

    def after(ref, *, max_age):
        asked.append(max_age)
        return remote(state="dead", rev=2)

    monkeypatch.setattr(route, "get", after)
    source = world.backend.handoff(REMOTE, t.HandoffSpec(), WEB)["from"]
    assert (source.state, source.host_stale, asked) == ("dead", False, [0])

    silent = Refused("host_down", "box2 did not answer", host="box2", status="timeout")
    world.fake(monkeypatch, "get", silent)  # the handoff was done all the same
    out = world.backend.handoff(REMOTE, t.HandoffSpec(), WEB)
    assert out["card"].key == "fake-new"
    assert (out["from"].ref, out["from"].host_stale) == (REMOTE, True)


def test_a_streams_poll_of_an_unknown_agent_is_answered_soon(world, monkeypatch):
    world.fake(monkeypatch, "resolve", NotFound("no agent"))
    with pytest.raises(NotFound):
        world.backend.transcript("box2/fake-gone", since="c1")
    ((_, args, options),) = world.calls
    assert args == ("box2/fake-gone",) and options["max_age"] > 0 and options["wait"] < 2


def test_features(world):
    features = world.backend.features()
    assert features["groups"] and features["hosts"] and features["mcp"] and features["search"]


def test_the_contributor_provides_the_backend(world):
    provided, ready = {}, []
    api = SimpleNamespace(
        bus=world.bus,
        services=SimpleNamespace(
            provide=lambda name, value, version: provided.update({name: value})
        ),
        on_ready=ready.append,
    )
    RealFleetBackend().register(api)
    assert isinstance(provided["core.backend"], FleetBackend)
    points = SimpleNamespace(items=lambda name: ())
    ready[0](SimpleNamespace(points=points, paths=world.ctx.paths, config=world.ctx.config))


def test_a_remote_change_is_told_once(world, monkeypatch):
    world.box2(remote())
    world.backend.fleet()
    world.fake(monkeypatch, "set_user_fields", remote(rev=2, pinned=True))
    world.backend.act(REMOTE, "pin", {"pinned": True}, WEB)
    world.box2(remote(rev=2, pinned=True))  # what the next poll finds
    world.backend.fleet()
    assert [e.scope for e in world.changed()] == [REMOTE]  # at once, not again from the poll
    world.events.clear()
    world.fake(monkeypatch, "delete", REMOTE)
    world.backend.delete(REMOTE, None, WEB)
    world.box2()
    world.backend.fleet()
    assert [e.scope for e in world.changed()] == [REMOTE]


def test_the_booted_fleet_backend_serves_the_settings(tmp_path):
    from agentctl_core.auth.contrib import Auth
    from agentctl_core.kernel.boot import boot
    from agentctl_core.kernel.corepoints import CorePoints
    from agentctl_core.web.contrib import WebCore

    ctx = make_context(tmp_path)
    parts = [CorePoints(), Auth(), WebCore(), RealFleetBackend()]
    booted = boot(parts, paths=ctx.paths, config=ctx.config)
    backend = booted.services.require("core.backend", ">=1.0")
    assert backend.features()["settings"]
    assert backend.settings()["values"]["core"]["web.session.idle_days"] == 7.0
    saved = backend.settings_save("web", {"web.threads": 8}, None, WEB)
    assert saved["values"]["web"]["web.threads"] == 8
    booted.bus.close()


def test_the_booted_fleet_backend_has_the_seams_of_plugins(world, monkeypatch):
    """Card fields that refresh, host fields and references: what the served backend must take."""
    from agentctl_core.kernel.boot import boot
    from agentctl_core.kernel.contrib import CardField, HostField, RefResolver
    from agentctl_core.kernel.corepoints import CorePoints

    topic = {"name": "old"}

    class Demo:
        id = owner = "demo"
        requires: tuple[str, ...] = ()
        optional: tuple[str, ...] = ()

        def register(self, api) -> None:
            field = CardField("demo.topic", lambda rec: dict(topic), refresh="demo.changed")
            api.points.contribute("core.card_fields", field)
            seen = HostField("demo.host", lambda conf, row: {"name": conf.name, "up": row.up})
            api.points.contribute("core.host_fields", seen)
            found = RefResolver("job", lambda ident: {"label": "Job", "text": f"data {ident}"})
            api.points.contribute("core.refs", found)

    parts = [CorePoints(), RealFleetBackend(), Demo()]
    booted = boot(parts, paths=world.ctx.paths, config=world.ctx.config)
    try:
        backend = booted.services.require("core.backend", ">=1.0")
        card = world.start()
        world.box2(remote())

        def topics() -> dict:
            return {c.ref: c.x.get("demo.topic") for c in backend.fleet(all=True).cards}

        assert topics() == {card.ref: {"name": "old"}, REMOTE: {"name": "old"}}
        told, came = [], threading.Event()
        backend.subscribe(lambda e: e.name == "agent.cards" and (told.append(e.data), came.set()))
        rev = backend.fleet().rev
        topic["name"] = "new"
        booted.bus.publish(t.Event("demo.changed", {"refs": [card.ref]}))
        assert came.wait(5)
        assert told == [{"refs": [card.ref]}]
        assert topics() == {card.ref: {"name": "new"}, REMOTE: {"name": "old"}}
        assert backend.fleet().rev > rev  # so that an open page is given the new cards

        hosts = {row.name: row.x.get("demo.host") for row in backend.hosts()}
        assert hosts["box1"] == {"name": "box1", "up": True}
        assert hosts["box2"] == {"name": "box2", "up": True}

        report = {"added": ["@job:7"], "failed": []}
        out = backend.act(card.ref, "send", {"text": "see @job:7"}, WEB)
        assert out["refs"] == report
        world.fake(monkeypatch, "send", lambda ref, text, **kw: remote(rev=2))
        out = backend.act(REMOTE, "send", {"text": "see @job:7"}, WEB)
        assert out["refs"] == report
        sent = world.calls[-1][1][1]
        assert sent.startswith("see @job:7\n\n") and "data 7" in sent
        agent = t.Actor("cli", human=False, agent="box1/other")
        assert "refs" not in backend.act(REMOTE, "send", {"text": "see @job:7"}, agent)
        assert world.calls[-1][1][1] == "see @job:7"  # only a person's references are resolved
    finally:
        booted.bus.close()
