import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import (
    Actor,
    DuplicateSpec,
    HandoffSpec,
    Limit,
    StartSpec,
    TurnPage,
)
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context
from agentctl_core.web.realbackend import AgentsBackend

WEB = Actor("web", human=True, device="d1", via="click")


@pytest.fixture
def world(tmp_path):
    ctx = make_context(tmp_path, tmux=FakeTmux())
    harness = InMemoryHarness()
    undo = [records.use(ctx), install_harness(harness)]
    bus = Bus()
    backend = AgentsBackend(bus)
    card = backend.start(StartSpec(kind="memory", cwd=str(tmp_path), actor=WEB))
    yield ctx, harness, backend, card
    bus.close()
    for fn in reversed(undo):
        fn()


def refused(code, call):
    with pytest.raises(Refused) as caught:
        call()
    assert caught.value.code == code


def test_files(world) -> None:
    _, harness, backend, card = world
    done = backend.upload(card.ref, "a.txt", iter([b"abc"]), 3, None, WEB)
    args = {"text": "see", "attachments": [{"rel": done.rel, "bytes": 3, "mime": done.mime}]}
    backend.act(card.ref, "send", args, WEB)
    assert done.rel in harness.submitted[-1][1]
    args["attachments"] = [{"rel": done.rel + "x", "bytes": 3}]
    refused("bad_request", lambda: backend.act(card.ref, "send", args, WEB))
    assert backend.outbox(card.ref) == ()


def test_continue_needs_an_ended_limit(world) -> None:
    ctx, harness, backend, card = world
    refused("bad_request", lambda: backend.act(card.ref, "continue", {}, WEB))

    def limit(reset_at):
        fields = {"limit": Limit("limit", reset_at=reset_at)}
        ctx.store.set_state(card.key, "limited", source="hook", event="t", fields=fields)

    limit(backend.now() + 3600)
    refused("busy", lambda: backend.act(card.ref, "continue", {}, WEB))
    limit(backend.now() - 1)
    assert backend.act(card.ref, "continue", {}, WEB)["card"].state == "working"
    assert harness.submitted == [(card.key, "continue")]


def test_the_operations_get_the_arguments(world, monkeypatch) -> None:
    card, backend = world[3], world[2]
    calls = []

    def spy(name, result):
        def call(*args, **kwargs):
            calls.append((name, args, kwargs))
            return result

        monkeypatch.setattr(agents, name, call)

    rec = agents.get(card.ref)
    for name in ("handoff", "duplicate", "revive", "set_model"):
        spy(name, rec)
    for name in ("handoff_preview", "delete", "delete_dead", "search", "sessions"):
        spy(name, name)
    spy("model_catalogue", ("m",))
    assert backend.handoff(card.ref, HandoffSpec(), WEB)["from"].ref == card.ref
    assert backend.duplicate(card.ref, DuplicateSpec(), WEB).ref == card.ref
    assert backend.revive(card.ref, "s", WEB).ref == card.ref
    assert backend.act(card.ref, "model", {"model": "m1"}, WEB)["card"].ref == card.ref
    assert backend.handoff_preview(card.ref, HandoffSpec(), WEB) == "handoff_preview"
    assert backend.delete(card.ref, None, WEB) == "delete"
    assert backend.delete_dead([card.ref], WEB, dry_run=True) == "delete_dead"
    assert backend.search("word", scope="host:box1") == "search"
    assert calls[-1] == ("search", ("word",), {"refs": None, "limit": 50})
    backend.search("word", scope=card.ref)
    assert calls[-1][2]["refs"] == [card.ref]
    assert backend.sessions(kind="fake") == "sessions"
    assert backend.models(kind="fake") == ("m",)
    with pytest.raises(NotImplementedError, match=r"^planned: "):
        backend.search("word", scope="group:g")
    refused("unsupported", lambda: backend.models(kind="fake", host="box2"))
    refused(
        "stale", lambda: backend.act(card.ref, "model", {"model": "m", "expect_since": "x"}, WEB)
    )
    refused("bad_request", lambda: backend.act(card.ref, "model", {}, WEB))


def test_screen_fit_is_passed_on(world, monkeypatch) -> None:
    _, _, backend, card = world
    seen = []
    monkeypatch.setattr(agents, "peek", lambda ref, **kwargs: seen.append(kwargs) or TurnPage)
    backend.screen(card.ref)
    backend.screen(card.ref, fit=(80, 24))
    assert "fit" not in seen[0] and seen[1]["fit"] == (80, 24)


def test_complete_and_choices(world) -> None:
    backend = world[2]
    assert backend.complete_dir(host=None, path="~/").exists
    assert backend.start_options().hosts[0].name == "box1"
