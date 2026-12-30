"""How the panes of a workspace behave under the hand: headers, the grip, the gutters of edit
mode, drop regions, a conversation that stays put while its pane changes size, and chats in narrow
panes."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from agentctl_core.web.fixture import agent_refs

from .conftest import App, phone_page
from .test_ws_view import THREE, mount, pane

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module

TYPES = """([ref]) => {
  const t = window.__t;
  const all = [t.panel('graph'), t.panel('list'), t.panel('inbox'), t.panel('chat', { ref: null }),
    t.panel('chat', { ref }), t.panel('x-missing')];
  const row = (from) => t.split('h', all[from], t.split('h', all[from + 1], all[from + 2]), 0.33);
  t.set(t.split('v', row(0), row(3)));
}"""

# a chat above, the list below: [chat pane, list pane]
TWO = """([ref]) => {
  const t = window.__t;
  const chat = t.panel('chat', { ref });
  const list = t.panel('list');
  t.ids = { a: chat.id, list: list.id };
  t.set(t.split('h', chat, list));
}"""

# five panes of a fifth each, three of them chats: [chat, chat, list, chat, timeline]
FIVE = """([a, b, c]) => {
  const t = window.__t;
  const all = [t.panel('chat', { ref: a }), t.panel('chat', { ref: b }), t.panel('list'),
    t.panel('chat', { ref: c }), t.panel('timeline')];
  const right = t.split('h', all[2], t.split('h', all[3], all[4]), 0.33);
  t.set(t.split('h', t.split('h', all[0], all[1]), right, 0.4));
}"""

# per chat pane: [rows of its tabs, tabs cut off, whether Send shows words, width of the box]
NARROW = """() => [...document.querySelectorAll('.ws-area > .wsp .chat')].map((chat) => {
  const tabs = [...chat.querySelectorAll('.chat-tab')];
  const tops = new Set(tabs.map((tab) => Math.round(tab.getBoundingClientRect().top)));
  const pane = chat.closest('.wsp').getBoundingClientRect();
  const cut = tabs.filter((tab) => tab.getBoundingClientRect().right > pane.right + 1).length;
  const words = chat.querySelector('.composer .send span');
  const box = chat.querySelector('.composer textarea').getBoundingClientRect().width;
  // the menu shares a row with the state or the tabs
  const menu = chat.querySelector('.head-menu').getBoundingClientRect();
  const middle = menu.top + menu.height / 2;
  const rows = ['.chat-meta', '.tabs'].map((s) => chat.querySelector(s).getBoundingClientRect());
  const beside = rows.some((r) => r.top <= middle && middle <= r.bottom);
  return [tops.size, cut, words ? words.checkVisibility() : false, Math.round(box), beside];
})"""

SIZES = """() => [...document.querySelectorAll('.ws-area > .wsp')].map((e) => {
  const r = e.getBoundingClientRect();
  const log = e.querySelector('.log');
  return [r.x, r.y, r.width, r.height, log ? log.scrollTop : 0];
})"""


def test_every_kind_of_pane_has_the_same_header(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, _):
        mount(page)
        page.evaluate(TYPES, [refs["long"]])
        panes = page.locator(".ws-area > .wsp")
        expect(panes).to_have_count(6)
        for held in panes.all():
            box = held.bounding_box()
            title = held.locator(".wsp-t").bounding_box()
            grip = held.locator(".wsp-grip").bounding_box()
            close = held.locator(".wsp-h [data-act=close]").bounding_box()
            assert box and title and grip and close
            assert title["x"] < box["x"] + box["width"] / 2 and title["x"] < grip["x"]
            assert grip["x"] > box["x"] + box["width"] * 0.6 and grip["y"] < box["y"] + 48
            assert close["x"] > grip["x"]


def test_the_grip_and_the_split_buttons(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, _):
        mount(page)
        page.evaluate(TWO, [refs["long"]])
        head = pane(page, "a").locator(".wsp-h")
        for act, name in (("split-h", "Split right"), ("split-v", "Split down")):
            expect(head.locator(f"[data-act={act}]")).to_have_attribute("aria-label", name)
        shapes = [head.locator(f"[data-act={a}]").inner_html() for a in ("split-h", "split-v")]
        assert shapes[0] != shapes[1]
        grip = head.locator(".wsp-grip")
        expect(grip).to_have_attribute("aria-label", "Move panel")
        expect(grip).to_have_attribute("title", "Drag to move · right-click for options")
        menu = page.get_by_role("menu")
        grip.click()
        page.wait_for_timeout(200)
        expect(menu).to_have_count(0)  # a mouse click only focuses
        grip.focus()
        page.keyboard.press("Shift+F10")
        expect(menu).to_be_visible()
        page.keyboard.press("Escape")
        expect(menu).to_have_count(0)
        expect(grip).to_be_focused()


def test_edit_gutters_are_big_mitred_and_leave_the_panes_alive(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, _):
        mount(page)
        page.evaluate(TWO, [refs["long"]])
        page.evaluate("() => { window.__probe = document.querySelector('.ws-area > .wsp'); }")
        area = page.locator(".ws-area").bounding_box()
        assert area
        page.evaluate("() => window.__t.view.setEdit(true)")
        expect(page.locator(".ws-gut:visible")).to_have_count(4)
        size = page.evaluate(
            "() => parseFloat(getComputedStyle(document.querySelector('.ws-area'))"
            ".getPropertyValue('--ws-gut'))"
        )
        assert 56 <= size <= 96
        first = pane(page, "a").bounding_box()
        assert first and first["x"] - area["x"] >= size - 1
        # in a corner the diagonal decides which gutter it is
        for fx, fy, zone in ((0.3, 0.6, "left"), (0.6, 0.3, "top")):
            hit = page.evaluate(
                "([x, y]) => window.__t.view.hitAt(x, y)",
                [area["x"] + size * fx, area["y"] + size * fy],
            )
            assert hit == {"to": None, "zone": zone, "gutter": True}
        page.evaluate("() => window.__t.view.setEdit(false)")
        expect(page.locator(".ws-gut:visible")).to_have_count(0)
        assert page.evaluate("() => window.__probe === document.querySelector('.ws-area > .wsp')")


def test_drop_regions_follow_the_diagonals_and_the_centre(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, _):
        mount(page)
        page.evaluate(TWO, [refs["long"]])
        box = pane(page, "list").bounding_box()
        assert box

        def zone(fx: float, fy: float) -> Any:
            point = [box["x"] + box["width"] * fx, box["y"] + box["height"] * fy]
            return page.evaluate("([x, y]) => window.__t.view.hitAt(x, y)?.zone", point)

        for fx, fy, want in (
            (0.5, 0.5, "center"),
            (0.5, 0.25, "center"),
            (0.5, 0.72, "center"),
            (0.5, 0.1, "top"),
            (0.5, 0.9, "bottom"),
            (0.12, 0.5, "left"),
            (0.88, 0.5, "right"),
            (0.05, 0.1, "left"),
            (0.1, 0.05, "top"),
        ):
            assert zone(fx, fy) == want, (fx, fy)


def test_a_conversation_at_its_end_stays_there(app: App) -> None:
    refs = agent_refs()
    gap = (
        "() => { const e = document.querySelector('.ws-area > .wsp .log');"
        " return e.scrollHeight - e.scrollTop - e.clientHeight; }"
    )
    with app.page() as (page, _):
        mount(page)
        page.evaluate(TWO, [refs["long"]])
        expect(pane(page, "a").locator(".turn").first).to_be_visible()
        page.wait_for_function(
            "() => { const e = document.querySelector('.ws-area > .wsp .log');"
            " return e && e.scrollHeight > e.clientHeight + 100; }"
        )
        page.wait_for_timeout(500)
        assert page.evaluate(gap) < 2
        # narrower, then lower: the text wraps anew and the window shrinks
        for tree in (
            "t.split('h', a, b, 0.3)",
            "t.split('v', a, b, 0.4)",
        ):
            page.evaluate(
                "() => { const t = window.__t; const { a, b } = t.ws.root; t.set(" + tree + "); }"
            )
            page.wait_for_timeout(500)
            assert page.evaluate(gap) < 2, tree

        # letting go of a divider moves nothing that was already drawn
        divider = page.locator(".wsd").first.bounding_box()
        assert divider
        x, y = divider["x"] + divider["width"] / 2, divider["y"] + divider["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x, y - 60, steps=8)
        page.wait_for_timeout(300)
        before = page.evaluate(SIZES)
        page.mouse.up()
        page.wait_for_timeout(600)
        after = page.evaluate(SIZES)
        for held, settled in zip(before, after, strict=True):
            assert all(abs(p - q) <= 3 for p, q in zip(held, settled, strict=True)), (before, after)


def test_an_empty_chat_becomes_live_and_back(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, _):
        mount(page)
        page.evaluate(TWO, [None])
        held = pane(page, "a")
        expect(held.locator(".ws-emptychat")).to_be_visible()
        for ref, turns in ((refs["long"], True), (None, False)):
            page.evaluate(
                "ref => { const t = window.__t; const { a, b } = t.ws.root;"
                " t.set(t.split('h', { ...a, state: { ref } }, b)); }",
                ref,
            )
            if turns:
                expect(held.locator(".turn").first).to_be_visible()
                expect(held.locator(".ws-emptychat")).to_have_count(0)
            else:
                expect(held.locator(".ws-emptychat")).to_be_visible()
                expect(held.locator(".chat")).to_have_count(0)


def test_a_phone_has_no_split_buttons_and_no_drop_regions(app: App) -> None:
    refs = agent_refs()
    with phone_page(app) as (page, _):
        mount(page)
        page.evaluate(THREE, [refs["long"], refs["permission"]])
        expect(page.locator(".ws-area > .wsp")).to_have_count(3)
        expect(page.locator("[data-act^=split]")).to_have_count(0)
        assert page.evaluate("() => window.__t.view.hitAt(195, 400)") is None


def test_five_narrow_panes_keep_each_chat_on_one_row_of_tabs_and_a_box_to_write_in(
    app: App,
) -> None:
    refs = agent_refs()
    with app.page(size={"viewport": {"width": 900, "height": 700}}) as (page, _):
        mount(page)
        page.evaluate(FIVE, [refs["long"], refs["unseen"], refs["permission"]])
        expect(page.locator(".ws-area > .wsp .chat .chat-tab")).to_have_count(9)
        found = page.evaluate(NARROW)
        assert len(found) == 3
        for rows, cut, words, box, beside in found:
            assert (rows, cut, words, beside) == (1, 0, False, True), found
            assert box >= 40, found
