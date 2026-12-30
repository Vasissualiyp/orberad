"""What a graph layer of a plugin can do, with a real pointer and real keys."""

from __future__ import annotations

import re
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect

from agentctl_core.testing import browser

from .conftest import App, node, sheet
from .test_graph import camera, opened, selected
from .test_graph_drag import DEMO, DOCS, NONE, REFS, centre, core, disc, empty_spot, hold, writes
from .test_ws_view import mount

# a layer a plugin would contribute, put into the base's own list of layers; the tests steer it
# through window.mine
_MINE = """window.mine = {log: [], drags: [], destroyed: 0, pill: null, drop: null, heat: false};
points.contribute('core.graph_controls', {id: 'test.heat', label: 'Heat', icon: 'grid',
  pressed: () => window.mine.heat, run: () => { window.mine.heat = !window.mine.heat; }});
points.contribute('core.graph_controls', {id: 'test.never', label: 'Never',
  hidden: () => true, run: () => {}});
points.contribute('core.graph_layers', {id: 'test.mine', z: 45,
  mount: (ctx) => { window.mine.ctx = ctx; },
  frame: (ctx) => {
    if (ctx.drag) window.mine.drags.push(ctx.drag);
    window.mine.now = ctx.drag;
    window.mine.armed = ctx.armed;
  },
  destroy: () => { window.mine.destroyed += 1; },
  picture: (ctx, gid) => {
    const {x, y, w, h} = ctx.groupBox(gid);
    const cell = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    const set = {class: 'my-cell', x: x - w / 2, y: y - h / 2, width: w, height: h};
    for (const [name, value] of Object.entries(set)) cell.setAttribute(name, value);
    return [cell];
  },
  hit: (ctx, x, y, {purpose}) => {
    const {drop, pill, press} = window.mine;
    if (purpose === 'press' && press) return {kind: 'group', id: press};
    if (purpose === 'drop') return drop && {kind: 'group', id: drop};
    const on = pill && Math.hypot(x - pill.x, y - pill.y) < 20;
    return on ? {kind: 'pill', id: 'one'} : null;
  },
  tap: (ctx, found) => window.mine.log.push(['tap', found.id]),
  hover: (ctx, found) => window.mine.log.push(['hover', found && found.id]),
});
for (const [id, z] of LAYERS) {"""


# empty ground far enough from the edges that no quick zone comes over it
_GROUND = """() => {
  const svg = document.querySelector('.graph-svg');
  const box = svg.getBoundingClientRect();
  for (let y = box.bottom - 200; y > box.top + 150; y -= 17) {
    for (let x = box.left + 200; x < box.right - 200; x += 17) {
      if (document.elementFromPoint(x, y) === svg) return [x, y];
    }
  }
  return null;
}"""


def with_mine(page: Any) -> None:
    def serve(route: Any) -> None:
        answer = route.fetch()
        body = answer.text().replace("for (const [id, z] of LAYERS) {", _MINE)
        route.fulfill(response=answer, body=body)

    page.route("**/builtins/graph.js", serve)


def put_pill(page: Any, at: tuple[float, float]) -> None:
    """A thing of the layer's own, 20 world units around the screen point."""
    page.evaluate(
        """([x, y]) => {
          const box = document.querySelector('.graph-svg').getBoundingClientRect();
          const {camera} = window.mine.ctx;
          window.mine.pill = {x: (x - box.left - camera.x) / camera.k,
                              y: (y - box.top - camera.y) / camera.k};
        }""",
        list(at),
    )


def said(page: Any) -> list[list[Any]]:
    return page.evaluate("() => window.mine.log")


def test_a_layers_own_thing_takes_taps_and_hovers(app: App) -> None:
    with opened(app, script=with_mine) as page:
        core(page, "long").click()
        expect(selected(page)).to_have_count(1)
        page.wait_for_url(re.compile(r"/app/agents/box\d/"))
        page.keyboard.press("Escape")
        page.wait_for_url(re.compile(r"/app/agents$"))
        spot = empty_spot(page)
        put_pill(page, spot)
        page.mouse.move(*spot)
        page.wait_for_function("() => window.mine.log.length === 1")
        page.mouse.move(spot[0], spot[1] - 200)
        page.wait_for_function("() => window.mine.log.length === 2")
        assert said(page) == [["hover", "one"], ["hover", None]]

        # a tap goes to the layer; the selection and the fit stay as they are
        before = camera(page)
        page.evaluate("() => (window.mine.log.length = 0)")
        page.mouse.dblclick(*spot)
        page.wait_for_function("() => window.mine.log.filter((e) => e[0] === 'tap').length === 2")
        expect(selected(page)).to_have_count(1)
        assert camera(page) == before

        # a press that moves pans, and is no tap
        page.evaluate("() => (window.mine.log.length = 0)")
        page.mouse.move(*spot)
        page.mouse.down()
        page.mouse.move(spot[0] + 60, spot[1] - 40, steps=4)
        page.mouse.up()
        expect(page.locator(".graph-camera")).not_to_have_attribute("transform", before)
        assert [e for e in said(page) if e[0] == "tap"] == []


def test_a_layer_sees_the_drag_and_says_where_a_drop_lands(app: App) -> None:
    with opened(app, script=with_mine) as page:
        node(page, REFS["long"]).wait_for()
        posted = writes(page)
        page.evaluate("(gid) => (window.mine.drop = gid)", DEMO)
        spot = empty_spot(page)
        hold(page, core(page, "long"), spot)
        page.wait_for_function("() => window.mine.now?.target?.id === 'g-demo-project'")
        drag = page.evaluate("() => window.mine.now")
        assert drag["kind"] == "agent" and drag["ids"] == [REFS["long"]]
        assert drag["op"] == "set" and drag["ghost"] is None
        assert page.evaluate("() => Object.isFrozen(window.mine.now)")
        page.mouse.up()
        page.wait_for_function("() => window.mine.now === null")
        assert posted == [{"op": "set", "ids": [REFS["long"]], "group": DEMO}]

        # with no layer in the way the empty ground is a new group; its place stays while asked
        page.evaluate("() => (window.mine.drop = null)")
        page.wait_for_timeout(400)  # the node glides to its new place
        spot = page.evaluate(_GROUND)
        hold(page, core(page, "long"), spot)
        page.wait_for_function("() => window.mine.now?.op === 'new-group'")
        page.mouse.up()
        sheet(page).get_by_label("Name").wait_for()
        assert page.evaluate("() => window.mine.now.ghost.r > 0")
        sheet(page).get_by_role("button", name="Cancel").click()
        page.wait_for_function("() => window.mine.now === null")


def test_names_still_take_hold_of_their_group(app: App) -> None:
    with opened(app, script=with_mine) as page:
        name = page.locator(f'.circle-name[data-label="{DOCS}"]')
        expect(name).to_be_visible()
        name.click(button="right")
        expect(page.get_by_role("menuitem").first).to_be_visible()
        page.keyboard.press("Escape")
        hold(page, name, empty_spot(page))
        page.wait_for_function("() => window.mine.now?.kind === 'group'")
        assert page.evaluate("() => window.mine.now.gid") == DOCS
        page.keyboard.press("Escape")
        page.mouse.up()


def test_a_claim_hides_what_the_base_draws_of_groups(app: App) -> None:
    with opened(app, script=with_mine) as page:
        names = page.locator(".graph-svg .circle-name")
        expect(names).to_have_count(3)
        page.evaluate("() => window.mine.ctx.claimGroups(true)")
        expect(page.locator(".graph-svg")).to_have_attribute("data-groups", "claimed")
        expect(names).to_have_count(0)
        expect(disc(page, NONE)).to_be_hidden()
        page.evaluate("() => window.mine.ctx.claimGroups(false)")
        expect(names).to_have_count(3)
        expect(disc(page, NONE)).to_be_visible()


def test_the_claimer_adds_its_picture_of_a_dragged_group(app: App) -> None:
    with opened(app, script=with_mine) as page:
        name = page.locator(f'.circle-name[data-label="{DOCS}"]')
        expect(name).to_be_visible()
        box = page.evaluate("(gid) => window.mine.ctx.groupBox(gid)", DOCS)
        page.evaluate("() => window.mine.ctx.claimGroups(true)")
        page.evaluate("(gid) => (window.mine.press = gid)", DOCS)
        hold(page, page.locator(f'.nd[data-ref="{REFS["long"]}"]'), empty_spot(page))
        ghost = page.locator(".graph-svg-ghost")
        expect(ghost.locator("rect.my-cell")).to_have_count(1)
        # the whole cell is in the picture, at the size it has in the graph
        k = page.evaluate("() => window.mine.ctx.camera.k")
        size = ghost.locator("rect.my-cell").bounding_box()
        assert abs(size["width"] - box["w"] * k) < 3
        frame = ghost.bounding_box()
        assert frame["x"] <= size["x"] + 1 and frame["width"] >= size["width"] - 1
        page.keyboard.press("Escape")
        page.mouse.up()


def test_a_layer_knows_what_a_double_tap_armed(app: App) -> None:
    with opened(app, browser.PHONE, script=with_mine) as page:
        page.wait_for_timeout(400)
        ring = disc(page, DOCS).bounding_box()
        start = (ring["x"] + ring["width"] / 2, ring["y"] + 1)
        page.touchscreen.tap(*start)
        page.touchscreen.tap(*start)
        page.wait_for_function("() => window.mine.armed?.kind === 'group'")
        assert page.evaluate("() => window.mine.armed.id") == DOCS
        page.touchscreen.tap(*empty_spot(page))
        page.wait_for_function("() => window.mine.armed === null")


def test_a_layer_takes_the_keys_and_room_for_a_panel(app: App) -> None:
    with opened(app, script=with_mine) as page:
        page.locator(".graph-svg").focus()
        page.evaluate(
            """() => {
              window.mine.keys = [];
              window.mine.ctx.grabKeys((event) => {
                window.mine.keys.push(event && `${event.type} ${event.key}`);
                return event?.key !== 'Escape';
              });
            }"""
        )
        page.keyboard.press("ArrowRight")
        page.keyboard.press("Shift")
        expect(selected(page)).to_have_count(0)
        assert page.evaluate("() => window.mine.keys") == [
            "keydown ArrowRight",
            "keyup ArrowRight",
            "keydown Shift",
            "keyup Shift",
        ]
        # Escape it does not take ends the grab, and the commands have the keys again
        page.keyboard.press("Escape")
        assert page.evaluate("() => window.mine.keys.slice(-2)") == ["keydown Escape", None]
        page.keyboard.press("ArrowRight")
        expect(selected(page)).to_have_count(1)

        # room for a panel: a fit leaves it free
        width = page.evaluate("() => window.mine.ctx.size().w")
        page.evaluate(
            """(w) => {
              const {ctx} = window.mine;
              ctx.inset('panel', {right: w / 2});
              ctx.fit();
            }""",
            width,
        )
        left = page.locator(".graph-svg").bounding_box()["x"]
        page.wait_for_function(
            "(edge) => [...document.querySelectorAll('.graph-svg .gc .disc')]"
            ".every((d) => d.getBoundingClientRect().right <= edge)",
            arg=left + width / 2,
        )
        assert centre(disc(page, DOCS))[0] < left + width / 2


def test_a_layer_hears_that_its_graph_has_ended(app: App) -> None:
    with opened(app, script=with_mine) as page:
        mount(page)
        page.evaluate(
            "() => window.__t.set(window.__t.split('h', "
            "window.__t.panel('graph'), window.__t.panel('list')))"
        )
        page.locator(".ws-area .graph-svg .nd").first.wait_for()
        before = page.evaluate("() => window.mine.destroyed")
        page.evaluate("() => window.__t.set(window.__t.panel('list'))")
        expect(page.locator(".ws-area .graph-svg")).to_have_count(0)
        assert page.evaluate("() => window.mine.destroyed") == before + 1


def test_a_plugins_control_stands_in_the_toolbar(app: App) -> None:
    with opened(app, script=with_mine) as page:
        heat = page.get_by_role("toolbar", name="Graph").get_by_role("button", name="Heat")
        expect(heat).to_have_attribute("aria-pressed", "false")
        heat.click()
        expect(heat).to_have_attribute("aria-pressed", "true")
        assert page.evaluate("() => window.mine.heat") is True
        # changed elsewhere: a layer that asks for a frame has the controls read again
        page.evaluate("() => { window.mine.heat = false; window.mine.ctx.paint(); }")
        expect(heat).to_have_attribute("aria-pressed", "false")
        expect(page.get_by_role("button", name="Never")).to_have_count(0)


def test_a_plugins_control_is_in_the_more_sheet_of_a_phone(app: App) -> None:
    with opened(app, browser.PHONE, script=with_mine) as page:
        page.locator(".ribbon").get_by_role("button", name="More").click()
        section = page.locator(".more-graph")
        section.get_by_role("checkbox", name="Heat").check()
        expect(section.get_by_role("checkbox", name="Heat")).to_be_checked()
        assert page.evaluate("() => window.mine.heat") is True
        expect(section.get_by_text("Never")).to_have_count(0)


_INSERT = """(ref) => {
  const {sdk} = window.mine.ctx;
  const {sid} = sdk.state.get().fleet.cards[ref];
  const data = {kind: 'agent', payload: {ref, sid}, handled: false};
  sdk.events.emit('composer.insert', data);
  return [data.handled, sid];
}"""


def test_a_reference_goes_into_the_box_that_is_seen(app: App) -> None:
    with opened(app, script=with_mine) as page:
        node(page, REFS["long"]).wait_for()
        assert page.evaluate(_INSERT, REFS["stream"])[0] is False  # no box is open
        core(page, "long").click()
        box = page.locator(".chat-composer textarea")
        expect(box).to_be_visible()
        page.locator(".graph-svg").focus()
        handled, sid = page.evaluate(_INSERT, REFS["stream"])
        assert handled is True
        expect(box).to_have_value(re.compile(f"@agent:{sid} ?$"))
        expect(page.locator(".graph-svg")).to_be_focused()
        # a click with Shift goes the same way, and goes on in the box
        core(page, "long").click(modifiers=["Shift"])
        expect(box).to_have_value(re.compile("@agent:.+@agent:"))
        expect(box).to_be_focused()
