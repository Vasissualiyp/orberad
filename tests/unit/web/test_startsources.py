"""StartOptions.sources: the chips of core.start_sources, within a budget and cut to size."""

from __future__ import annotations

import logging
import threading

from agentctl_core.kernel.contrib import StartSource
from agentctl_core.model.types import Actor, HostRef
from agentctl_core.testing import web
from agentctl_core.web import startsources
from agentctl_core.web.backend import KindInfo, StartOptions
from agentctl_core.web.routes.contrib import ApiRoutes

ALICE = Actor("web", human=True, role="owner")


def test_options_are_collected_in_order_and_cut_to_size() -> None:
    asked = []

    def templates(ctx):
        asked.append(ctx)
        return [
            {
                "id": "review",
                "label": "Review\nthe branch",
                "detail": "d" * 500,
                "disabled": None,
                "fill": {
                    "kind": "claude",
                    "prompt": "p" * 5000,
                    "cwd": 7,
                    "env": {"X": "1"},
                    "actor": "owner",
                },
            },
            {"id": "off", "disabled": "needs a worktree"},
            *({"id": f"o{n}"} for n in range(20)),
        ]

    found = startsources.collect(
        [
            StartSource("templates.recent", "Templates", templates),
            StartSource("b.x", "B", lambda ctx: []),
        ],
        {"group": "g-a", "host": None, "kind": "claude", "actor": ALICE},
    )
    assert [s["id"] for s in found] == ["templates.recent", "b.x"]
    assert asked == [{"group": "g-a", "host": None, "kind": "claude", "actor": ALICE}]
    first, off = found[0]["options"][:2]
    assert first["label"] == "Review the branch" and len(first["detail"]) == 200
    assert first["fill"] == {"kind": "claude", "prompt": "p" * 4096}
    assert (off["label"], off["disabled"], off["fill"]) == ("off", "needs a worktree", {})
    assert len(found[0]["options"]) == startsources.OPTIONS_MAX and found[1]["options"] == []


def test_late_failing_and_strange_sources_are_left_out(caplog) -> None:
    release = threading.Event()

    def late(ctx):
        release.wait(5)
        return [{"id": "late"}]

    items = [
        StartSource("a.late", "Late", late),
        StartSource("b.boom", "Boom", lambda ctx: 1 / 0),
        StartSource("c.dict", "Dict", lambda ctx: {"id": "x"}),
        StartSource("d.noid", "No id", lambda ctx: [{"label": "x"}]),
        StartSource("e.good", "Good", lambda ctx: [{"id": "ok"}]),
    ]
    try:
        with caplog.at_level(logging.WARNING):
            found = startsources.collect(items, {}, budget_s=0.2)
    finally:
        release.set()
    assert [s["id"] for s in found] == ["e.good"]
    for name in ("a.late", "b.boom", "c.dict", "d.noid"):
        assert name in caplog.text


def test_no_sources_no_work() -> None:
    assert startsources.collect([], {}) == ()


class Backend(web.StubBackend):
    def start_options(self, **asked):
        return StartOptions((HostRef("box1", local=True),), (KindInfo("fake", "Fake"),))


class Sources:
    id, owner = "templates", "templates"

    def register(self, api):
        def options(ctx):
            return [{"id": "t1", "label": f"for {ctx['group']}", "fill": {"cwd": "/srv"}}]

        api.points.contribute("core.start_sources", StartSource("templates.t", "T", options))


def test_the_choices_route_carries_the_sources() -> None:
    with web.InProcessServer([ApiRoutes(), Sources()], Backend()) as server:
        answer = server.session().get("/api/new/choices?group=g-a").json()
    assert answer["sources"] == [
        {
            "id": "templates.t",
            "label": "T",
            "options": [
                {
                    "id": "t1",
                    "label": "for g-a",
                    "detail": "",
                    "disabled": None,
                    "fill": {"cwd": "/srv"},
                }
            ],
        }
    ]
    assert answer["kinds"][0]["id"] == "fake"
