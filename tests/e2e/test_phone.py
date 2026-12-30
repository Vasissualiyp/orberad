"""A phone: one view at a time, a ribbon, and a composer that stays in reach."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from agentctl_core.testing import browser
from agentctl_core.web.fixture import agent_refs

from .conftest import App, by_rank, card, open_agent, ribbon, sheet, swipe, toast


def no_sideways_scroll(page) -> None:
    widths = page.evaluate(
        "() => [document.documentElement.scrollWidth, window.innerWidth,"
        " ...[...document.querySelectorAll('.scroll')].map(e => e.scrollWidth - e.clientWidth)]"
    )
    assert widths[0] <= widths[1], widths
    assert all(extra <= 0 for extra in widths[2:]), widths


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_list_chat_and_back(app: App, theme: str) -> None:
    with app.page(size=browser.PHONE, theme=theme) as (page, _):
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        expect(page.locator(".ribbon")).to_be_visible()
        expect(page.locator(".rail")).to_be_hidden()
        expect(page.locator(".chat")).to_be_hidden()
        by_rank(page)
        scroller = page.locator(".list .scroll")
        scroller.evaluate("e => (e.scrollTop = 250)")
        ref = agent_refs()["marked"]
        card(page, ref).scroll_into_view_if_needed()
        kept = scroller.evaluate("e => e.scrollTop")
        assert kept > 0
        open_agent(page, ref)
        expect(page.locator(".pane-list")).to_be_hidden()
        expect(page.get_by_role("button", name="Back")).to_be_visible()
        # the name on one line between Back and the menu, the state under it
        title = page.locator(".chat-title")
        expect(title).to_be_visible()
        back = page.get_by_role("button", name="Back").bounding_box()
        menu = page.get_by_role("button", name="Agent actions").bounding_box()
        name = title.bounding_box()
        assert back["x"] + back["width"] <= name["x"] + 1, (back, name)
        assert name["x"] + name["width"] <= menu["x"] + 1, (name, menu)
        assert menu["x"] + menu["width"] <= 390
        assert name["height"] < 30, "one line"
        assert title.evaluate("e => getComputedStyle(e).textOverflow") == "ellipsis"
        expect(page.locator(".send span")).to_be_hidden()
        expect(page.get_by_role("button", name="Send")).to_be_visible()
        page.get_by_role("button", name="Back").click()
        page.wait_for_url(re.compile(r"/app/agents$"))
        expect(page.locator(".pane-list")).to_be_visible()
        assert scroller.evaluate("e => e.scrollTop") == kept
        open_agent(page, ref)
        page.go_back()
        expect(page.locator(".pane-list")).to_be_visible()


def test_the_composer_stays_on_screen(app: App) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        open_agent(page, agent_refs()["long"])
        page.locator(".turn").first.wait_for()
        box = page.locator("[data-composer]")
        box.tap()
        expect(box).to_be_focused()
        expect(box).to_be_in_viewport(ratio=1)
        expect(page.get_by_role("button", name="Send")).to_be_in_viewport(ratio=1)
        assert box.evaluate("e => parseFloat(getComputedStyle(e).fontSize)") >= 16
        # a smaller visible height, as with the keyboard open
        page.set_viewport_size({"width": 390, "height": 450})
        expect(box).to_be_in_viewport(ratio=1)
        assert page.locator("[data-log]").evaluate(
            "e => e.scrollHeight - e.scrollTop - e.clientHeight < 40"
        )
        box.fill("one\ntwo")
        page.keyboard.press("Enter")
        assert box.input_value().endswith("\n"), "Enter is a new line on a phone"


def test_nothing_scrolls_sideways_at_320(app: App) -> None:
    size = {**browser.PHONE, "viewport": {"width": 320, "height": 700}}
    with app.page(size=size) as (page, _):
        by_rank(page)
        page.locator(".card").first.wait_for()
        no_sideways_scroll(page)
        for purpose in ("hostile", "stream", "long", "permission"):
            page.goto(app.url + "app/agents/" + agent_refs()[purpose])
            page.locator(".turn").first.wait_for()
            no_sideways_scroll(page)


SLOTS = ["fleet", "inbox", "new", "filter", "view", "fit", "more"]


def by_id(page) -> dict:
    return {slot["id"]: slot for slot in ribbon(page)}


def test_the_ribbon_is_the_same_everywhere(app: App) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        by_rank(page)
        page.locator(".card").first.wait_for()
        assert [slot["id"] for slot in ribbon(page)] == SLOTS
        slots = by_id(page)
        assert slots["fleet"]["active"] and slots["fleet"]["badge"]
        assert slots["inbox"]["badge"] and slots["filter"]["enabled"]
        assert slots["new"]["enabled"] and slots["view"]["enabled"]
        assert not slots["fit"]["enabled"]
        page.locator('.ribbon [data-slot="inbox"]').tap()
        page.wait_for_url(re.compile(r"/app/inbox$"))
        assert [slot["id"] for slot in ribbon(page)] == SLOTS
        assert by_id(page)["inbox"]["active"]
        page.locator('.ribbon [data-slot="filter"]').tap()
        expect(sheet(page)).to_be_visible()
        sheet(page).get_by_role("combobox", name="Filter").fill("lead")
        expect(page.locator('.ribbon [data-slot="filter"] .ribbon-dot')).to_be_visible()
        page.go_back()
        expect(sheet(page)).to_have_count(0)
        assert by_id(page)["filter"]["dot"]
        page.get_by_role("button", name="Clear the filter lead").tap()
        assert not by_id(page)["filter"]["dot"]
        page.locator('.ribbon [data-slot="fleet"]').tap()
        page.wait_for_url(re.compile(r"/app/agents$"))
        open_agent(page, agent_refs()["marked"])
        assert [slot["id"] for slot in ribbon(page)] == SLOTS
        assert not by_id(page)["filter"]["enabled"]
        page.goto(app.url + "app/nowhere")
        expect(page.get_by_text("No such page.", exact=False).first).to_be_visible()
        assert [slot["id"] for slot in ribbon(page)] == SLOTS


def test_the_ribbon_makes_room_for_the_keyboard(app: App) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        open_agent(page, agent_refs()["long"])
        page.locator(".turn").first.wait_for()
        box = page.locator("[data-composer]")
        bar = page.locator(".ribbon")
        assert bar.bounding_box()["y"] >= box.bounding_box()["y"] + box.bounding_box()["height"]
        box.tap()
        expect(bar).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 544})
        expect(bar).to_be_hidden()
        expect(box).to_be_in_viewport(ratio=1)
        box.evaluate("e => e.blur()")
        expect(bar).to_be_visible()


def edge_swipe(page, x: float) -> None:
    session = page.context.new_cdp_session(page)
    for kind, at in (("touchStart", x), ("touchMove", x + 60), ("touchMove", x + 120)):
        session.send(
            "Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": at, "y": 300}]}
        )
    session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    session.detach()


def test_a_swipe_from_the_edge_goes_back(app: App) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        ref = agent_refs()["marked"]
        open_agent(page, ref)
        edge_swipe(page, 60)
        page.evaluate("() => new Promise(done => setTimeout(done, 200))")
        assert page.url.endswith(ref)
        edge_swipe(page, 10)
        page.wait_for_url(re.compile(r"/app/agents$"))


def test_more_holds_every_page_once(app: App) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        by_rank(page)
        more = page.locator('.ribbon [data-slot="more"]')
        more.tap()
        shown = page.get_by_role("dialog", name="More")
        expect(shown).to_be_visible()
        pages = shown.locator("[data-page]").evaluate_all("n => n.map(e => e.dataset.page)")
        named = (
            "agents inbox workspaces new groups timeline hosts notifications settings plugins keys"
            " devices"
        )
        assert pages == named.split()
        for name in ("Show ended", "All", "Dark"):
            expect(shown.get_by_label(name, exact=True)).to_be_attached()
        expect(shown.get_by_role("button", name="Sign out")).to_be_visible()
        expect(shown.get_by_role("button", name="Keyboard help")).to_have_count(0)
        assert by_id(page)["more"]["active"]
        page.go_back()
        expect(shown).to_have_count(0)
        assert not by_id(page)["more"]["active"]
        more.tap()
        shown.get_by_label("Show ended").check()
        expect(card(page, agent_refs()["dead"])).to_be_attached()
        shown.get_by_role("button", name="About").tap()
        expect(page.get_by_role("dialog", name="About")).to_contain_text("AGPL")


def test_a_finger_reaches_the_command_palette(app: App) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        by_rank(page)
        page.locator('.ribbon [data-slot="more"]').tap()
        page.get_by_role("dialog", name="More").get_by_role("button", name="Commands").tap()
        palette = page.get_by_role("dialog", name="Command palette")
        expect(palette).to_be_visible()
        expect(page.get_by_role("dialog", name="More")).to_have_count(0)
        palette.get_by_role("combobox").fill("inbox")
        palette.get_by_role("option").first.tap()
        page.wait_for_url(re.compile(r"/app/inbox"))
        expect(palette).to_have_count(0)


def test_a_toast_sits_above_the_ribbon_and_the_message_box(app: App) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        refs = agent_refs()
        swipe(page, card(page, refs["background"]), 220)
        note = toast(page, "Marked done")
        expect(note).to_be_visible()
        bar = page.locator(".ribbon").bounding_box()
        box = note.bounding_box()
        assert box["y"] + box["height"] <= bar["y"], (box, bar)
        first = page.locator(".card").first.bounding_box()
        assert box["y"] >= first["y"] + first["height"], "not over the first card"
        # in a conversation, above the message box
        page.goto(f"{app.url}app/agents/{refs['long']}")
        page.locator(".chat-composer").wait_for()
        page.get_by_role("button", name="Agent actions").click()
        page.get_by_role("menuitem", name="Mark done").click()
        note = toast(page, "Marked done").first
        expect(note).to_be_visible()
        composer = page.locator(".chat-composer").bounding_box()
        box = note.bounding_box()
        assert box["y"] + box["height"] <= composer["y"], (box, composer)
