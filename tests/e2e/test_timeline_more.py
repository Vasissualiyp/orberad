"""The timeline's further ways in and its gestures: from the graph, by the keys, with two
fingers, while zooming, and with a kind of event a plugin adds."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.types import Event
from agentctl_core.testing import browser, plugins, web

from .conftest import App, graph_page, node, wait_idle
from .test_graph_drag import DEMO, REFS, disc
from .test_real import agent  # noqa: F401 - the fixture of a real, fake-harness agent
from .test_timeline import _data, _num, _open, _ready, _until, shared  # noqa: F401

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module


def test_the_graph_leads_to_an_agents_and_a_groups_timeline(app: App) -> None:
    with graph_page(app) as (page, _):
        node(page, REFS["long"]).wait_for()
        page.locator(".graph-svg").focus()
        page.keyboard.press("j")
        chosen = page.locator(".graph-svg .nd.sel")
        expect(chosen).to_have_count(1)
        ref = chosen.get_attribute("data-ref")
        page.keyboard.press("t")
        page.wait_for_url(re.compile(r"/app/timeline/"))
        expect(page.locator(".tl-scope")).to_have_value(ref)
        expect(page.locator(".tl-lab.lane")).to_have_count(1)

        page.goto(f"{app.url}app/agents")
        node(page, REFS["long"]).wait_for()
        page.wait_for_timeout(400)  # the circles settle
        box = disc(page, DEMO).bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] - 2)  # the ring
        page.mouse.down()
        page.mouse.move(box["x"] + 40, box["y"] + 40, steps=8)
        zone = page.locator('.qzone[data-action="group-history"]')
        expect(zone).to_be_visible()
        to = zone.bounding_box()
        page.mouse.move(to["x"] + to["width"] / 2, to["y"] + to["height"] / 2, steps=4)
        page.mouse.move(to["x"] + to["width"] / 2, to["y"] + to["height"] / 2)
        page.mouse.up()
        page.wait_for_url(re.compile(r"/app/timeline/group"))
        expect(page.locator(".tl-scope")).to_have_value(f"group:{DEMO}")
        page.locator(".tl-lab.lane").first.wait_for()
        expect(page.locator(".tl-lab.sec")).to_have_count(0)


def test_the_range_pan_and_end_keys(shared: App) -> None:  # noqa: F811
    with _open(shared) as (page, _):
        _ready(page, shared)
        page.locator(".tl").focus()
        keys = page.keyboard
        keys.press("[")  # the fixture's two days open on 7d: two steps down to 1h
        keys.press("[")
        _until(page, "+document.querySelector('.tl').dataset.span === 3600")
        keys.press("]")
        keys.press("]")
        _until(page, "+document.querySelector('.tl').dataset.span === 604800")
        keys.press("[")
        _until(page, "+document.querySelector('.tl').dataset.span === 86400")

        # the range is set at once; the times it shows follow with the next frame
        page.wait_for_function(
            "() => { const d = document.querySelector('.tl').dataset;"
            " return d.until - d.since === 86400; }"
        )
        since = _num(page, "since")
        keys.press("ArrowLeft")
        _until(page, f"+document.querySelector('.tl').dataset.since < {since - 20000}")
        assert _data(page, "follow") == "0"
        keys.press("ArrowRight")
        _until(page, f"+document.querySelector('.tl').dataset.since > {since - 100}")

        current = page.locator(".tl-lab[aria-selected=true]")
        first = page.locator(".tl-lab").first.get_attribute("data-sec")
        keys.press("Shift+G")
        expect(current).to_have_count(1)
        last = page.locator(".tl-lab.lane").last.get_attribute("data-ref")
        expect(current).to_have_attribute("data-ref", last)
        keys.press("g")
        keys.press("g")
        expect(page.locator(".tl-lab.sec.cur")).to_have_attribute("data-sec", first)
        expect(current).to_have_count(0)


def test_an_ended_agent_has_a_name_and_its_events(shared: App) -> None:  # noqa: F811
    with _open(shared) as (page, _):
        _ready(page, shared)
        ended = page.locator('.tl-lab.lane[data-ref="box1/claude-gone01"]')
        expect(ended).to_contain_text("Try the old parser")
        ended.click()
        panel = page.locator(".tl-panel")
        expect(panel).to_contain_text("Try the old parser")
        expect(panel.locator(".tl-evs li").first).to_have_text(re.compile(r"\S"))
        expect(panel).not_to_contain_text("Could not load")
        # nothing to open: the panel says why and offers no dead buttons
        expect(panel.locator(".tl-removed")).to_have_text("This agent was removed.")
        expect(panel.get_by_role("button", name="Open agent")).to_have_count(0)
        expect(panel.get_by_role("button", name="Open conversation here")).to_have_count(0)
        expect(panel.get_by_role("button", name="Filter to this agent")).to_be_visible()
        page.locator(".tl-lab.lane:not([data-ref*=gone])").first.click()
        expect(panel.get_by_role("button", name="Open agent")).to_be_visible()
        expect(panel.locator(".tl-removed")).to_have_count(0)


def _fingers(session: Any, kind: str, y: float, *xs: float) -> None:
    points = [{"x": x, "y": y, "id": i} for i, x in enumerate(xs)]
    session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})


def test_two_fingers_zoom_the_lanes_on_a_phone(shared: App) -> None:  # noqa: F811
    with _open(shared, size=browser.PHONE) as (page, _):
        page.goto(f"{shared.url}app/timeline")
        page.locator('.tl-tabs [data-t="lanes"]').tap()
        _until(page, "+document.querySelector('.tl').dataset.rows > 0")
        wait_idle(page)
        box = page.locator(".tl-cv").bounding_box()
        mid, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        session = page.context.new_cdp_session(page)

        def pinch(start: int, end: int) -> None:
            _fingers(session, "touchStart", y, mid - start, mid + start)
            for step in range(1, 9):
                half = start + (end - start) * step / 8
                _fingers(session, "touchMove", y, mid - half, mid + half)
            _fingers(session, "touchEnd", y)

        span = _num(page, "span")
        pinch(30, 120)
        _until(page, f"+document.querySelector('.tl').dataset.span < {span / 2}")
        assert page.evaluate("visualViewport.scale") == 1  # the page itself was not zoomed
        closer = _num(page, "span")
        pinch(120, 30)
        _until(page, f"+document.querySelector('.tl').dataset.span > {closer * 2}")
        session.detach()


_BLITS = """() => { window.__blits = 0;
  const draw = CanvasRenderingContext2D.prototype.drawImage;
  CanvasRenderingContext2D.prototype.drawImage = function (...args) {
    if (this.canvas.classList.contains('tl-cv')) window.__blits += 1;
    return draw.apply(this, args);
  }; }"""

# a notch of the wheel, two painted frames, and how often a kept bitmap was put on the canvas
_NOTCH = """async () => { const c = document.querySelector('.tl-cv'), r = c.getBoundingClientRect();
  const frame = () => new Promise(done => requestAnimationFrame(done));
  const found = [];
  for (let i = 0; i < 4; i++) {
    window.__blits = 0;
    c.dispatchEvent(new WheelEvent('wheel', {deltaY: -120, clientX: r.x + r.width / 2,
      clientY: r.y + 80, bubbles: true, cancelable: true}));
    await frame(); await frame();
    found.push(window.__blits);
  }
  return found; }"""


def test_zooming_paints_shapes_and_panning_reuses_a_bitmap(shared: App) -> None:  # noqa: F811
    with _open(shared) as (page, _):
        _ready(page, shared)
        page.evaluate(_BLITS)
        page.locator(".tl").focus()
        page.keyboard.press("ArrowLeft")
        _until(page, "window.__blits > 0")
        wait_idle(page)
        assert page.evaluate(_NOTCH) == [0, 0, 0, 0]  # a stretched bitmap would blur
        page.wait_for_timeout(400)
        page.evaluate("window.__blits = 0")
        page.keyboard.press("ArrowLeft")
        _until(page, "window.__blits > 0")


_TEXTS = """(() => { window.__texts = new Set();
  const fill = CanvasRenderingContext2D.prototype.fillText;
  CanvasRenderingContext2D.prototype.fillText = function (text, ...rest) {
    window.__texts.add(String(text));
    return fill.call(this, text, ...rest);
  }; })();"""

PING = """class Plugin:
    id = owner = "sample"

    def register(self, api):
        from agentctl_core.kernel.contrib import TimelineKind

        fields = {"type": "object", "properties": {"note": {"type": "string"}}}
        kind = TimelineKind("x.sample.ping", fields, glyph="Ψ")
        api.points.contribute("core.timeline_kinds", kind)
"""


def test_a_plugins_kind_shows_with_its_glyph_and_words(
    agent: tuple[str, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    ref, _ = agent
    tree = plugins.make_tree(tmp_path / "sample", "sample", body=PING)
    plugins.home_with(tree, Path(os.environ["ACTL_HOME"]))
    hour_ago = iso(time.time() - 3600)
    Journal(Paths.from_env().journal_dir).append(
        Event("x.sample.ping", {"note": "from the plugin"}, ts=hour_ago, scope=ref)
    )
    with web.ServerProcess() as server, browser.browser_page() as page:
        watch = browser.watch_console(page)
        page.add_init_script(_TEXTS)
        browser.paired_page(server, page)
        page.goto(f"{server.url}app/timeline")
        page.locator(f'.tl-lab.lane[data-ref="{ref}"]').wait_for()
        page.wait_for_function("() => window.__texts.has('Ψ')")
        page.goto(f"{server.url}app/agents/{ref}")
        page.get_by_role("tab", name="History").click()
        expect(page.locator(".phist")).to_contain_text("Sample ping · note from the plugin")
        browser.assert_clean(watch)


# a move to a screen of another pixel ratio, which the browser tells only through a media query
_RATIO = """(() => {
  const real = window.matchMedia.bind(window);
  let ratio = window.devicePixelRatio;
  const told = [];
  Object.defineProperty(window, 'devicePixelRatio', {get: () => ratio, configurable: true});
  window.matchMedia = (query) => {
    const list = real(query);
    if (!query.includes('resolution')) return list;
    return {
      matches: list.matches,
      media: query,
      addEventListener: (name, fn) => told.push(fn),
      removeEventListener: (name, fn) => told.splice(told.indexOf(fn) >>> 0, 1),
    };
  };
  window.__move = (to) => {
    ratio = to;
    for (const fn of told.splice(0)) fn(new Event('change'));
  };
})();"""


def test_the_canvas_is_redrawn_sharp_on_a_screen_of_another_pixel_ratio(shared: App) -> None:  # noqa: F811
    with _open(shared) as (page, _):
        page.add_init_script(_RATIO)
        _ready(page, shared)
        sharp = (
            "(k) => { const c = document.querySelector('.tl-cv');"
            " return c.width === Math.round(c.getBoundingClientRect().width * k); }"
        )
        assert page.evaluate(sharp, 1)
        # the window keeps its size: only the ratio changes
        page.evaluate("window.__move(2)")
        page.wait_for_function(sharp, arg=2)
        page.evaluate("window.__move(1.5)")
        page.wait_for_function(sharp, arg=1.5)


# the seconds that the lanes on screen were loaded for
_LOADED = "(() => { const l = document.querySelector('.tl').__tl.state().loaded;"
_LOADED += " return l ? l.end - l.start : Infinity; })()"


def test_an_answer_that_a_newer_question_overtook_is_dropped(shared: App) -> None:  # noqa: F811
    with _open(shared) as (page, _):
        _ready(page, shared)
        held: list[Any] = []

        def hold(route: Any) -> None:  # a bound method is no handler to playwright
            held.append(route)

        page.route("**/api/history/lanes*", hold)
        page.locator('.tl-head [data-r="30d"]').click()
        page.wait_for_timeout(600)
        page.locator('.tl-head [data-r="1h"]').click()
        page.wait_for_timeout(600)
        assert len(held) == 2, [r.request.url for r in held]
        older, newer = held
        newer.continue_()
        _until(page, f"({_LOADED}) < 86400")
        older.continue_()
        page.wait_for_timeout(800)
        assert page.evaluate(_LOADED) < 86400  # still the range of the newer question
