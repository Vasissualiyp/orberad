"""The backend over the agent operations, with the in-memory harness and tmux."""

import pytest

from agentctl_core.agents import records
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import NotFound, Refused, TmuxError
from agentctl_core.kernel.types import Event
from agentctl_core.model.types import Actor, Patch, StartSpec
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context
from agentctl_core.web.realbackend import AgentsBackend, RealBackend

WEB = Actor("web", human=True, device="d1", via="click")


@pytest.fixture
def world(tmp_path):
    tmux = FakeTmux()
    ctx = make_context(tmp_path, tmux=tmux)
    harness = InMemoryHarness()
    undo = [records.use(ctx), install_harness(harness)]
    bus = Bus()
    backend = AgentsBackend(bus)

    def start(**more):
        spec = StartSpec(kind="memory", cwd=str(tmp_path), actor=WEB, **more)
        return backend.start(spec)

    yield None, ctx, tmux, harness, bus, backend, start
    bus.close()
    for fn in reversed(undo):
        fn()


def move(ctx, card, state):
    ctx.store.apply(card.key, Patch("Stop", state), source="hook")


def test_start_and_fleet_with_a_revision_that_follows_changes(world):
    _, ctx, _, _, _, backend, start = world
    empty = backend.fleet()
    assert empty.cards == () and empty.epoch == backend.epoch and len(backend.epoch) == 6
    card = start()
    fleet = backend.fleet()
    assert [c.ref for c in fleet.cards] == [card.ref] and fleet.rev > empty.rev
    assert backend.fleet().rev == fleet.rev
    assert fleet.hosts[0].local and fleet.hosts[0].counts == {card.word: 1}
    assert backend.hosts() == fleet.hosts
    move(ctx, card, "done")
    assert backend.fleet().rev > fleet.rev


def test_agent_view_is_redacted(world):
    _, ctx, _, _, _, backend, start = world
    card = start()
    ctx.store.set_fields(card.key, {"last_prompt": "password=hunter2-hunter2"}, source="web")
    view = backend.agent(card.key)
    assert view.card.ref == card.ref and "hunter2" not in view.record["last_prompt"]
    with pytest.raises(NotFound):
        backend.agent("box1/none")


def test_send_screen_and_stale(world):
    _, ctx, tmux, harness, _, backend, start = world
    card = start()
    move(ctx, card, "done")
    card = backend.agent(card.ref).card
    out = backend.act(card.ref, "send", {"text": "hi", "expect_since": card.state_since}, WEB)
    assert out["sent"] and out["card"].state == "working" and harness.submitted[-1][1] == "hi"
    with pytest.raises(Refused) as stale:
        backend.act(card.ref, "send", {"text": "x", "expect_since": card.state_since}, WEB)
    assert stale.value.code == "stale"
    assert stale.value.extra == {
        "state": "working",
        "state_since": out["card"].state_since,
    }
    tmux.screen = "a screen"
    assert backend.screen(card.ref, lines=10).text == "a screen"
    with pytest.raises(Refused):
        backend.act(card.ref, "send", {}, WEB)


def test_a_pane_that_closes_while_typing_is_not_found(world):
    _, _, tmux, harness, _, backend, start = world
    card = start()

    def die(rec, text):
        tmux.live.clear()
        raise TmuxError("can't find pane")

    harness.on_submit = die
    with pytest.raises(NotFound, match="pane is gone"):
        backend.act(card.ref, "send", {"text": "hi"}, WEB)


def test_another_tmux_failure_stays_one(world):
    _, _, _, harness, _, backend, start = world
    card = start()

    def fail(rec, text):
        raise TmuxError("broken")

    harness.on_submit = fail
    with pytest.raises(TmuxError):
        backend.act(card.ref, "send", {"text": "hi"}, WEB)


def test_kill_needs_the_sid_of_a_busy_agent(world):
    _, _, tmux, _, _, backend, start = world
    card = start(prompt="work")
    assert card.word == "working"
    since = card.state_since
    for args in ({"expect_since": since}, {"expect_since": since, "confirm_sid": "nope"}):
        with pytest.raises(Refused) as refused:
            backend.act(card.ref, "kill", args, WEB)
        assert refused.value.code == "confirm_required"
    with pytest.raises(Refused) as stale:
        backend.act(card.ref, "kill", {"expect_since": "2000-01-01T00:00:00+00:00"}, WEB)
    assert stale.value.code == "stale"
    out = backend.act(card.ref, "kill", {"expect_since": since, "confirm_sid": card.sid}, WEB)
    assert out["killed"] and out["card"].state == "dead" and tmux.killed


def test_kill_of_a_finished_agent_needs_no_sid(world):
    _, ctx, _, _, _, backend, start = world
    card = start()
    move(ctx, card, "done")
    card = backend.agent(card.ref).card
    out = backend.act(card.ref, "kill", {"expect_since": card.state_since}, WEB)
    assert out["card"].word == "dead"


def test_marks_and_labels(world):
    _, ctx, _, _, _, backend, start = world
    card = start()
    assert backend.act(card.ref, "pin", {"pinned": True}, WEB)["card"].pinned
    assert backend.act(card.ref, "label", {"label": "L"}, WEB)["card"].label == "L"
    assert backend.act(card.ref, "label", {"label": None}, WEB)["card"].label is None
    assert backend.act(card.ref, "name", {"name": "nn"}, WEB)["card"].name == "nn"
    assert backend.act(card.ref, "mark", {"state": "done"}, WEB)["card"].word == "done"
    move(ctx, card, "done")
    card = backend.agent(card.ref).card
    moved = backend.act(card.ref, "seen", {"expect_since": "2000-01-01T00:00:00+00:00"}, WEB)
    assert moved["seen"] is False and moved["why"]
    seen = backend.act(card.ref, "seen", {"expect_since": card.state_since}, WEB)
    assert seen["seen"] is True and not seen["card"].unseen
    for action, args in (("pin", {}), ("mark", {}), ("dance", {})):
        with pytest.raises(Refused) as refused:
            backend.act(card.ref, action, args, WEB)
        assert refused.value.code == "bad_request"
    with pytest.raises(Refused) as viewer:
        backend.act(card.ref, "pin", {"pinned": False}, Actor("web", role="viewer"))
    assert viewer.value.code == "viewer"


def test_start_options_name_the_known_harnesses(world, monkeypatch):
    backend = world[5]
    monkeypatch.setattr("shutil.which", lambda name: None)
    options = backend.start_options()
    assert [k.id for k in options.kinds if k.default] == ["fake"]
    assert options.defaults == {"kind": "fake", "host": "box1", "cwd": "~"}
    assert options.hosts[0].local
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    assert [k.id for k in backend.start_options().kinds if k.default] == ["claude"]


def test_subscribe_gets_agent_events(world):
    _, _, _, _, bus, backend, _ = world
    seen = []
    stop = backend.subscribe(seen.append)
    bus.publish(Event("agent.changed"))
    bus.publish(Event("device.added"))
    bus.drain()
    stop()
    bus.publish(Event("agent.changed"))
    bus.drain()
    assert [e.name for e in seen] == ["agent.changed"]


@pytest.mark.parametrize(
    "call",
    [
        lambda b: b.groups(),
        lambda b: b.group_op("new", {}, WEB, None),
    ],
)
def test_what_is_planned_says_so(world, call):
    with pytest.raises(NotImplementedError, match=r"^planned: "):
        call(world[5])


def test_the_contributor_provides_the_service(tmp_path):
    ctx = make_context(tmp_path)
    booted = boot([CorePoints(), RealBackend()], paths=ctx.paths, config=ctx.config)
    assert isinstance(booted.services.require("core.backend", ">=1.0"), AgentsBackend)
    booted.bus.close()
