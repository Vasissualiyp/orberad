"""Dragging in the graph, in a real browser over the fixture server."""

from __future__ import annotations

import math
import re
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect

from agentctl_core.web.fixture import agent_refs

from .conftest import (
    App,
    circle,
    fault,
    graph_page,
    node,
    phone_page,
    sheet,
    toast,
    touch_drag,
)
from .test_chat import until

REFS = agent_refs()
DOCS, DEMO, NONE = "g-docs", "g-demo-project", "__none"


def centre(locator: Any) -> tuple[float, float]:
    box = locator.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def core(page: Any, name: str) -> Any:
    return node(page, REFS[name]).locator(".core")


def disc(page: Any, gid: str) -> Any:
    return circle(page, gid).locator(".disc")


def places(page: Any) -> dict[str, str]:
    return page.eval_on_selector_all(
        ".graph-svg .gc",
        "n => Object.fromEntries(n.map(g => [g.dataset.gid, g.getAttribute('transform')]))",
    )


def writes(page: Any) -> list[dict[str, Any]]:
    """The group operations the page posts from now on."""
    seen: list[dict[str, Any]] = []
    page.on(
        "request",
        lambda r: (
            seen.append(r.post_data_json)
            if r.method == "POST" and r.url.endswith("/api/groups")
            else None
        ),
    )
    return seen


def hold(page: Any, source: Any, to: tuple[float, float]) -> None:
    """The mouse takes `source` to `to` and keeps its button down."""
    page.mouse.move(*centre(source))
    page.mouse.down()
    page.mouse.move(*to, steps=8)


def in_group(page: Any, name: str, group: str) -> None:
    expect(node(page, REFS[name])).to_have_attribute("aria-label", re.compile(f"in group {group}$"))


def inside(page: Any, gid: str, dx: float = 0, dy: float = 0) -> tuple[float, float]:
    x, y = centre(disc(page, gid))
    return x + dx, y + dy


def empty_spot(page: Any) -> tuple[float, float]:
    box = page.locator(".graph-svg").bounding_box()
    return box["x"] + 90, box["y"] + box["height"] - 50


def test_moves_new_groups_zones_and_circles(app: App) -> None:
    with graph_page(app) as (page, watch):
        node(page, REFS["long"]).wait_for()
        posted = writes(page)

        # the original stays, and the move shows before the server has answered
        held: list[Any] = []
        page.route("**/api/groups", lambda route: held.append(route))  # noqa: PLW0108
        before = node(page, REFS["long"]).get_attribute("transform")
        hold(page, core(page, "long"), inside(page, DEMO, 0, 70))
        expect(page.locator(".drag-ghost .nd")).to_have_count(1)
        expect(page.locator(".qzone")).to_have_count(6)
        expect(circle(page, DEMO)).to_have_attribute("data-drop", "")
        assert node(page, REFS["long"]).get_attribute("transform") == before
        page.mouse.up()
        in_group(page, "long", "demo-project")
        until(page, lambda: held)  # the page shows the move before the test hears of the request
        assert posted == [{"op": "set", "ids": [REFS["long"]], "group": DEMO}]
        held[0].continue_()
        page.unroute("**/api/groups")
        expect(toast(page, "to demo-project")).to_be_visible()

        # a refused write goes back
        page.wait_for_timeout(400)  # the node glides to its new place
        watch.allow(r"500")
        fault(page, "group_op", "500")
        hold(page, core(page, "long"), inside(page, DOCS, 0, 60))
        page.mouse.up()
        expect(toast(page, "Move failed")).to_be_visible()
        in_group(page, "long", "demo-project")

        # empty space asks for a name: nothing without one, a circle there with one
        del posted[:]
        spot = empty_spot(page)
        hold(page, core(page, "question"), spot)
        expect(page.locator(".new-circle:not(.leave)")).to_be_visible()
        page.mouse.up()
        sheet(page).get_by_role("button", name="Cancel").click()
        expect(page.locator(".new-circle:not(.leave)")).to_have_count(0)
        assert posted == []
        # a toast lying over the spot (the failure above stays) does not swallow the drop
        page.locator(".toasts").evaluate(
            "(el, [x, y]) => Object.assign(el.style, {right: `${innerWidth - x - 40}px`,"
            " top: `${y - 20}px`, left: 'auto', bottom: 'auto'})",
            list(spot),
        )
        expect(toast(page, "Move failed")).to_be_visible()
        hold(page, core(page, "question"), spot)
        page.mouse.up()
        name = sheet(page).get_by_label("Name")
        name.fill("review")
        name.press("Enter")
        in_group(page, "question", "review")
        page.wait_for_timeout(400)
        made = circle(page, "g-review")
        expect(made).to_be_visible()
        assert math.dist(centre(disc(page, "g-review")), spot) < 200

        # a quick zone runs its action and moves nothing
        del posted[:]
        hold(page, core(page, "permission"), inside(page, DEMO))
        page.mouse.move(*centre(page.locator('.qzone[data-action="mark-done"]')), steps=4)
        page.mouse.move(*centre(page.locator('.qzone[data-action="mark-done"]')))
        page.mouse.up()
        expect(node(page, REFS["permission"])).to_have_class(re.compile(r"\bw-done\b"))
        expect(page.locator(".qzone")).to_have_count(0)
        hold(page, core(page, "permission"), inside(page, DEMO))
        page.mouse.move(*centre(page.locator('.qzone[data-action="kill"]')), steps=4)
        page.mouse.move(*centre(page.locator('.qzone[data-action="kill"]')))
        page.mouse.up()
        expect(sheet(page)).to_contain_text("Kill")
        sheet(page).get_by_role("button", name="Cancel").click()
        # the new circle's place is written a moment after it was made
        assert [w for w in posted if w["op"] != "layout"] == []

        # two picked with Ctrl move together; one onto another offers a project
        for name in ("unseen", "limit"):
            core(page, name).click(modifiers=["Control"])
        expect(page.locator(".graph-svg .nd.picked")).to_have_count(2)
        hold(page, core(page, "unseen"), inside(page, DOCS, 0, 60))
        page.mouse.up()
        in_group(page, "unseen", "docs")
        in_group(page, "limit", "docs")
        page.wait_for_timeout(400)
        page.locator(".graph-svg").click(position={"x": 30, "y": 400})
        expect(page.locator(".graph-svg .nd.picked")).to_have_count(0)
        hold(page, core(page, "form"), centre(core(page, "multiselect")))
        page.mouse.up()
        expect(sheet(page)).to_contain_text("New project")
        page.keyboard.press("Escape")

        # a circle drag writes one patch and no other circle moves
        page.locator(".graph-controls [aria-label=Fit]").click()
        page.wait_for_timeout(1000)
        del posted[:]
        was = places(page)
        ring = disc(page, DOCS).bounding_box()
        start = (ring["x"] + ring["width"] / 2, ring["y"] + ring["height"] - 2)
        page.mouse.move(*start)
        page.mouse.down()
        # up and to the left, away from the controls in the corner
        page.mouse.move(start[0] - 60, start[1] - 40, steps=8)
        page.mouse.up()
        page.wait_for_timeout(1000)
        assert [w["op"] for w in posted] == ["layout"]
        now = places(page)
        assert now[DOCS] != was[DOCS]
        assert {g: p for g, p in now.items() if g != DOCS} == {
            g: p for g, p in was.items() if g != DOCS
        }


def test_a_finger_moves_a_circle_after_a_double_tap(app: App) -> None:
    with phone_page(app) as (page, _):
        page.locator('.ribbon [data-slot="view"]').click()
        node(page, REFS["long"]).wait_for()
        page.wait_for_timeout(400)
        posted = writes(page)
        ring = disc(page, DOCS).bounding_box()
        start = (ring["x"] + ring["width"] / 2, ring["y"] + 1)
        to = (start[0] - 40, start[1] + 150)

        camera = page.locator(".graph-camera").get_attribute("transform")
        touch_drag(page, start, to)
        expect(page.locator(".graph-camera")).not_to_have_attribute("transform", camera)
        assert posted == []

        ring = disc(page, DOCS).bounding_box()
        start = (ring["x"] + ring["width"] / 2, ring["y"] + 1)
        page.touchscreen.tap(*start)
        page.touchscreen.tap(*start)
        expect(circle(page, DOCS)).to_have_attribute("data-armed", "")
        touch_drag(page, start, (start[0] - 40, start[1] + 150))
        page.wait_for_timeout(1000)
        assert [w["op"] for w in posted] == ["layout"]
        assert DOCS in posted[0]["layouts"]
