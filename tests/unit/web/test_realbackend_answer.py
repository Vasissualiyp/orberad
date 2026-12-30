import pytest

from agentctl_core.agents import records
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import (
    Actor,
    Answer,
    Option,
    Permission,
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


def test_answer_maps_the_arguments(world) -> None:
    ctx, harness, backend, card = world
    permission = Permission("run", options=(Option(2, "No"),))
    rec = ctx.store.set_state(
        card.key, "needs_permission", source="hook", event="t", fields={"permission": permission}
    )
    args = {"expect_since": rec.state_since, "choice": 2, "label": "No"}
    out = backend.act(card.ref, "answer", args, WEB)
    assert out["answered"] and out["card"].state == "working"
    assert harness.answers == [(card.key, Answer(choice="2", label="No"))]


@pytest.mark.parametrize("args", [{}, {"choice": "1"}, {"expect_since": "x", "parts": 3}])
def test_answer_needs_its_arguments(world, args) -> None:
    _, _, backend, card = world
    refused("bad_request", lambda: backend.act(card.ref, "answer", args, WEB))


def test_around_and_tool_output_need_the_cap(world) -> None:
    _, harness, backend, card = world
    refused("unsupported", lambda: backend.transcript(card.ref, around="t1"))
    refused("unsupported", lambda: backend.tool_output(card.ref, "t1/x"))
    harness.caps = harness.caps | {"around", "tool_output"}
    page = TurnPage(turns=(), cursor="c")
    harness.transcript = lambda rec, cursor, limit, *, around=None: page
    harness.tool_output = lambda rec, ref: {"text": ref, "bytes": 3, "truncated": False}
    assert backend.transcript(card.ref, around="t1") is page
    assert backend.tool_output(card.ref, "t1/x").text == "t1/x"


def test_a_permission_answer_over_http_needs_number_and_label(world) -> None:
    from agentctl_core.testing import web
    from agentctl_core.web.routes.contrib import ApiRoutes

    ctx, harness, backend, card = world
    permission = Permission("Bash: ls", options=(Option(1, "Yes"), Option(2, "No")))
    rec = ctx.store.set_state(
        card.key, "needs_permission", source="hook", event="t", fields={"permission": permission}
    )
    body = {"confirm": True, "via": "click", "expect_since": rec.state_since, "choice": "1"}
    with web.InProcessServer([ApiRoutes()], backend) as server:
        http = server.session()
        bare = http.post(f"/api/agents/{card.ref}/answer", body)
        assert bare.status == 400 and bare.json()["code"] == "bad_request", bare.body
        assert harness.answers == []
        named = http.post(f"/api/agents/{card.ref}/answer", {**body, "label": "Yes"})
        assert named.status == 200, named.body
        assert named.json()["card"]["state"] == "working"
    assert harness.answers == [(card.key, Answer(choice="1", label="Yes"))]


def test_the_real_backend_can_answer(world) -> None:
    assert world[2].features() == dict.fromkeys(
        (
            *("answer", "uploads", "outbox", "search", "sessions", "handoff"),
            *("duplicate", "delete", "revive", "model_switch", "fit", "settings"),
            *("timeline", "workspaces", "notify", "plugins"),
        ),
        True,
    )
