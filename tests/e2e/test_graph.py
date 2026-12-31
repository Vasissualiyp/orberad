"""The graph view in a real browser, over the fixture server."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect

from orberad import web
from orberad.testing import browser
from orberad.web.fixture import agent_refs

from .conftest import App, hold_on_a_busy_page, node, post

REFS = agent_refs()
INTERACT = Path(web.__file__).parent / "static" / "graph" / "interact.js"
# clicks, the wheel and taps are the work of interact.js; a placeholder does nothing
needs_pointer = pytest.mark.skipif(
    "not built yet" in INTERACT.read_text(), reason="the graph takes no pointer input yet"
)

_PLACES = """() => Object.fromEntries([...document.querySelectorAll('.graph-svg .nd')]
  .map(n => [n.dataset.ref, n.getAttribute('transform')]))"""

_CIRCLES = """() => [...document.querySelectorAll('.graph-svg .gc')].map(g => {
  const [x, y] = g.getAttribute('transform').match(/-?[\\d.]+(e-?\\d+)?/g).map(Number);
  return {gid: g.dataset.gid, x, y, r: Number(g.querySelector('.disc').getAttribute('r'))};
})"""

# a layer a plugin would contribute, put into the base's own list of layers
_MINE = """points.contribute('core.graph_layers', {id: 'test.mine', z: 35,
  frame: (ctx) => ctx.g.setAttribute('data-nodes', ctx.model.nodes.size)});
  for (const [id, z] of LAYERS) {"""


@contextmanager
def opened(app: App, size: dict[str, Any] = browser.DESKTOP, script: Any = None) -> Iterator[Any]:
    """A paired page on the graph, which is what a wide screen starts with."""
    with app.page(size=size, pair=False) as (page, _):
        if script:
            script(page)
        page.goto(app.server.pair_link)
        page.wait_for_url(re.compile(r"/app/agents"))
        if size == browser.PHONE:
            page.locator('.ribbon [data-slot="view"]').click()
        page.locator(".graph-svg .nd").first.wait_for()
        yield page


def camera(page: Any) -> str:
    return page.locator(".graph-camera").get_attribute("transform")


def selected(page: Any) -> Any:
    return page.locator(".graph-svg :is(.nd, .pj).sel")


def centre(locator: Any) -> tuple[float, float]:
    box = locator.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def with_layer(page: Any) -> None:
    def serve(route: Any) -> None:
        answer = route.fetch()
        body = answer.text().replace("for (const [id, z] of LAYERS) {", _MINE)
        route.fulfill(response=answer, body=body)

    page.route("**/builtins/graph.js", serve)


def test_circles_keys_and_the_drawer(app: App) -> None:
    with opened(app, script=with_layer) as page:
        circles = page.evaluate(_CIRCLES)
        assert {c["gid"] for c in circles} == {"g-demo-project", "g-docs", "__none"}
        for i, a in enumerate(circles):
            for b in circles[i + 1 :]:
                assert math.dist((a["x"], a["y"]), (b["x"], b["y"])) >= a["r"] + b["r"]
        order = page.eval_on_selector_all(".graph-camera > g", "n => n.map(g => g.dataset.layer)")
        assert order[2:5] == ["projects", "test.mine", "nodes"]
        expect(page.locator('[data-layer="test.mine"]')).to_have_attribute(
            "data-nodes", re.compile(r"^\d+$")
        )

        # a change of state changes classes and nothing moves
        idle = REFS["long"]
        expect(node(page, idle)).to_have_class(re.compile(r"\bw-idle\b"))
        places = page.evaluate(_PLACES)
        post(page, f"/api/agents/{idle}/mark", {"state": "working", "via": "click"})
        expect(node(page, idle)).not_to_have_class(re.compile(r"\bw-idle\b"))
        assert page.evaluate(_PLACES) == places

        page.locator(".graph-svg").focus()
        page.keyboard.press("ArrowRight")
        expect(selected(page)).to_have_count(1)
        first = selected(page).get_attribute("aria-label")
        expect(selected(page)).to_be_focused()
        page.keyboard.press("ArrowRight")
        expect(selected(page)).not_to_have_attribute("aria-label", first)
        page.keyboard.press("Enter")
        page.wait_for_url(re.compile(r"/app/agents/box\d/"))
        expect(page.locator(".pane-chat .chat-title")).to_be_visible()
        # a drawer is narrow: the tabs take a row of their own, the title and facts the width
        head = page.locator(".pane-chat .chat-head")
        names = head.locator(".chat-names").bounding_box()
        tabs = head.locator(".tabs").bounding_box()
        assert tabs["y"] >= names["y"] + names["height"] - 1, (names, tabs)
        assert names["width"] >= 0.6 * head.bounding_box()["width"], names
        pill = head.locator(".pill").bounding_box()
        assert pill["x"] + pill["width"] <= names["x"] + names["width"] + 1
        kept = selected(page).get_attribute("aria-label")
        page.keyboard.press("Escape")
        page.wait_for_url(re.compile(r"/app/agents$"))
        expect(page.locator(".pane-chat")).to_be_hidden()
        expect(selected(page)).to_have_attribute("aria-label", kept)

        # the view survives the list and a reload
        page.keyboard.press("+")
        zoomed = camera(page)
        page.get_by_role("radio", name="List").first.check(force=True)
        expect(page.locator(".list .card").first).to_be_visible()
        page.keyboard.press("g")
        page.keyboard.press("v")
        expect(page.locator(".graph-svg .nd").first).to_be_visible()
        assert camera(page) == zoomed
        page.reload()
        page.locator(".graph-svg .nd").first.wait_for()
        assert camera(page) == zoomed


def test_projects_subagents_and_the_filter(app: App) -> None:
    with opened(app) as page:
        master = page.locator('.graph-svg .pj[data-pid="p-demo-project"]')
        expect(master).to_have_class(re.compile(r"\bmaster\b"))
        expect(master).to_have_attribute("data-ref", REFS["parent"])
        expect(node(page, REFS["stream"])).to_be_visible()
        expect(node(page, REFS["subagent"])).to_have_count(0)

        page.get_by_role("button", name="Subagents").click()
        expect(node(page, REFS["subagent"])).to_have_class(re.compile(r"\bsub\b"))
        expect(page.locator(".graph-svg .link.sub")).to_have_count(2)

        page.get_by_role("button", name="Fold masters").click()
        expect(node(page, REFS["stream"])).to_have_count(0)
        expect(node(page, REFS["subagent"])).to_have_count(0)
        expect(master.locator(".count")).to_have_text("3")
        expect(master.locator(".count")).to_be_visible()

        page.locator(".graph-filter input").fill("host:box2")
        expect(node(page, REFS["multiselect"])).not_to_have_class(re.compile(r"\bdim\b"))
        expect(page.locator(".graph-svg .nd.dim").first).to_be_attached()
        expect(node(page, REFS["unseen"])).to_have_class(re.compile(r"\bdim\b"))


def test_a_phone(app: App) -> None:
    def far_off(page: Any) -> None:
        page.add_init_script(
            "if (!localStorage.getItem('orberad.graph.view')) localStorage.setItem("
            "'orberad.graph.view', JSON.stringify({x: 40, y: 40, k: 0.3, fitted: false}))"
        )

    with opened(app, browser.PHONE, far_off) as page:
        box = page.locator(".graph-svg").bounding_box()
        assert box["width"] == 390 and box["height"] > 700
        expect(
            page.locator(".graph-legend, .graph-controls, .view-seg >> visible=true")
        ).to_have_count(0)
        expect(page.locator('.ribbon [data-slot="view"]')).to_have_text("List")
        before = camera(page)
        page.locator('.ribbon [data-slot="fit"]').click()
        expect(page.locator(".graph-camera")).not_to_have_attribute("transform", before)
        page.locator('.ribbon [data-slot="more"]').click()
        section = page.locator(".more-graph")
        expect(section.get_by_role("button", name="Arrange")).to_be_visible()
        section.get_by_text("Subagents").click()
        expect(node(page, REFS["subagent"])).to_be_attached()


@needs_pointer
def test_the_pointer(app: App) -> None:
    with opened(app) as page:
        node(page, REFS["long"]).click()
        page.wait_for_url(re.compile(re.escape(REFS["long"]) + "$"))
        expect(page.locator(".pane-chat .chat-title")).to_be_visible()
        page.keyboard.press("Escape")
        page.wait_for_url(re.compile(r"/app/agents$"))

        target = node(page, REFS["long"]).locator(".core")
        before = centre(target)
        page.mouse.move(*before)
        page.mouse.wheel(0, -200)
        page.wait_for_function(
            "([x, w]) => document.querySelector(`[data-ref='${x}'] .core`)"
            ".getBoundingClientRect().width > w",
            arg=[REFS["long"], 40],
        )
        assert math.dist(before, centre(target)) < 2

        zoomed = camera(page)
        page.mouse.dblclick(400, 700)
        expect(page.locator(".graph-camera")).not_to_have_attribute("transform", zoomed)


@needs_pointer
def test_a_tap_on_a_phone(app: App) -> None:
    with opened(app, browser.PHONE) as page:
        before = camera(page)
        page.touchscreen.tap(*centre(node(page, REFS["long"])))
        page.wait_for_url(re.compile(re.escape(REFS["long"]) + "$"))
        expect(page.locator(".pane-chat .chat-title, .pane-chat .chat-head").first).to_be_visible()
        page.go_back()
        expect(page.locator(".graph-svg")).to_be_visible()
        assert camera(page) == before


def test_a_hold_picks_an_agent_on_a_busy_page_too_and_a_tap_does_not(app: App) -> None:
    """The page hears late of the finger: what counts is how long the finger was down."""
    with opened(app, browser.PHONE) as page:
        target = node(page, REFS["long"])
        address = page.url
        hold_on_a_busy_page(page, target, busy_ms=300, held_ms=650)
        expect(target).to_have_class(re.compile(r"\bpicked\b"))
        assert page.url == address, "the hold did not open the agent"
        hold_on_a_busy_page(page, target, busy_ms=300, held_ms=650)
        expect(target).not_to_have_class(re.compile(r"\bpicked\b"))
        hold_on_a_busy_page(page, target, busy_ms=300, held_ms=350)
        page.wait_for_url(re.compile(re.escape(REFS["long"]) + "$"))


def test_two_hundred_agents_render_at_once(crowd_app: App) -> None:
    with crowd_app.page(pair=False, size=browser.DESKTOP) as (page, _):
        page.add_init_script("localStorage.setItem('orberad.view', JSON.stringify('list'))")
        page.goto(crowd_app.server.pair_link)
        page.locator(".list .card").first.wait_for()
        took = page.evaluate(
            """async () => {
              const start = performance.now();
              document.querySelector('.view-graph').click();
              while (document.querySelectorAll('.graph-svg .nd').length < 180) {
                await new Promise(done => setTimeout(done, 10));
              }
              await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
              return performance.now() - start;
            }"""
        )
        assert took < 1500, took


def test_a_fresh_fleet_stands_in_a_column_on_a_phone_with_a_slow_sheet(app: App) -> None:
    """No stored places: the circles are placed by the view's shape, which the graph's own sheet
    gives. It comes late here, after the first layout."""
    with app.page(size=browser.PHONE) as (page, _):
        assert post(page, "/api/groups", {"op": "layout", "reset": True})
        held: list[Any] = []
        page.route("**/css/graph.css", lambda route: held.append(route))  # noqa: PLW0108
        page.reload()
        page.locator('.ribbon [data-slot="view"]').click()
        page.locator(".graph-svg .nd").first.wait_for(state="attached")
        page.evaluate("() => new Promise((done) => setTimeout(done, 300))")  # frames went by
        assert held
        held[0].continue_()
        column = """(circles) => {
          const span = (of) => Math.max(...circles.map(of)) - Math.min(...circles.map(of));
          return circles.length > 2 && span((c) => c.x) < 1 && span((c) => c.y) > 99;
        }"""
        page.wait_for_function(f"() => ({column})(({_CIRCLES})())")
