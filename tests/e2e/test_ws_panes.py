"""The panes of the workspaces page: splits, sizes, saving, menus, the drop preview and limits."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from . import test_workspaces
from .conftest import App, post, retry, sheet, step, toast
from .test_workspaces import (
    at,
    chat,
    head,
    hold,
    leaf,
    lit,
    make,
    opened,
    pane,
    posts,
    saved,
    shape,
    split,
    tree_is,
    until,
    visit,
)

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module

app = test_workspaces.app  # the fixture: one server for the module


def boxes(page: Any) -> list[tuple[str, int, int]]:
    return page.locator(".wsp").evaluate_all(
        "all => all.map(e => { const r = e.getBoundingClientRect();"
        " return [e.dataset.type, Math.round(r.width), Math.round(r.height)]; })"
    )


def ratio(page: Any, wid: str) -> float:
    return saved(page, wid)["root"]["ratio"]


def drag_divider(page: Any, by: int) -> None:
    # off its middle, where another divider may end on it
    x, y = at(page.locator('.wsd[data-path=""]'), 0.5, 0.2)
    hold(page, (x, y), (x + by, y))
    page.mouse.up()


def test_splits_from_the_header_and_the_divider_are_there_after_a_reload(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-size", leaf("aaaaaaaa"))
        visit(app, page, "w-size")
        for act, panel in (("split-h", "timeline"), ("split-v", "chat")):
            page.locator(f".wsp [data-act={act}]").last.click()
            sheet(page).locator(f'.ws-choice[data-type="{panel}"]').click()
        tree_is(page, "w-size", ("h", "list", ("v", "timeline", "chat")))
        before = int(page.locator('.wsd[data-path=""]').get_attribute("aria-valuenow"))
        drag_divider(page, 180)
        until(page, lambda: ratio(page, "w-size") > 0.6)
        now = int(page.locator('.wsd[data-path=""]').get_attribute("aria-valuenow"))
        assert now > before
        sizes = boxes(page)
        page.reload()
        expect(page.locator(".wsp")).to_have_count(3)
        assert int(page.locator('.wsd[data-path=""]').get_attribute("aria-valuenow")) == now
        for old, new in zip(sizes, boxes(page), strict=True):
            assert old[0] == new[0] and abs(old[1] - new[1]) <= 4 and abs(old[2] - new[2]) <= 4


def test_leaving_the_page_saves_at_once_and_a_lost_server_is_said(app: App) -> None:
    with opened(app) as (page, watch):
        watch.allow(r"(?i)events|ERR_|connection|interrupted|Failed to load")
        make(page, "w-leave", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-leave")
        drag_divider(page, 150)
        page.goto(app.url + "app/inbox")  # well within the moment that saving waits for
        page.goto(app.url + "app/workspaces/w-leave")
        expect(page.locator(".wsp")).to_have_count(2)
        until(page, lambda: ratio(page, "w-leave") > 0.55)
        expect(page.locator(".ws-offline")).to_be_hidden()
        sent = posts(page)
        page.route("**/api/events*", lambda route: route.abort())
        post(page, "/api/x/fixture/streams/drop", {})
        expect(page.locator(".ws-offline")).to_be_visible()
        pane(page, "aaaaaaaa").locator("[data-act=close]").click()
        page.wait_for_timeout(1300)
        assert sent == []
        page.unroute("**/api/events*")
        step(page, seconds=10)
        retry(page)
        expect(page.locator(".ws-offline")).to_be_hidden()
        until(page, lambda: saved(page, "w-leave")["root"]["type"] == "panel")


def test_a_menu_changes_the_type_and_an_iframe_does_not_swallow_a_drag(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-menu", split(leaf("aaaaaaaa"), leaf("bbbbbbbb", "inbox")))
        visit(app, page, "w-menu")
        pane(page, "bbbbbbbb").locator(".wsp-h").click(button="right", position={"x": 60, "y": 12})
        rows = page.get_by_role("menuitem")
        # the Inbox has a page of its own: the registry of pages says so
        menu = ["Split right…", "Split down…", "Change type…", "Equalize", "Open in its page"]
        expect(rows).to_have_text([*menu, "Close"])
        rows.filter(has_text="Change type").click()
        sheet(page).locator('.ws-choice[data-type="timeline"]').click()
        tree_is(page, "w-menu", ("h", "list", "timeline"))
        grip = pane(page, "aaaaaaaa").locator("[data-act=grip]")
        grip.focus()
        page.keyboard.press("Shift+F10")
        expect(rows.first).to_be_visible()
        page.keyboard.press("Escape")
        expect(rows).to_have_count(0)
        # a frame of a panel takes no pointer while something is dragged over it
        page.locator('.wsp[data-type="timeline"] .wsp-b').evaluate(
            """body => { const f = document.createElement('iframe'); f.id = 'inner';
              f.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;border:0';
              body.append(f); }"""
        )
        hold(page, head(page, "aaaaaaaa"), at(page.locator("#inner")))
        expect(page.locator("#inner")).to_have_css("pointer-events", "none")
        page.mouse.up()
        tree_is(page, "w-menu", ("h", "timeline", "list"))


def test_the_mode_is_kept_on_this_device_and_the_preview_says_what_a_drop_does(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-mode", split(leaf("aaaaaaaa"), leaf("bbbbbbbb", "inbox")))
        visit(app, page, "w-mode")
        sent = posts(page)
        page.locator('.ws-mode [data-mode="edit"]').click()
        page.reload()
        expect(page.locator(".ws-pal")).to_be_visible()
        expect(page.locator(".wsp")).to_have_count(2)
        page.wait_for_timeout(1300)
        assert sent == []
        label = page.locator(".wsz-prev .wsz-lab")
        area = page.locator(".ws-area")
        hold(page, head(page, "bbbbbbbb"), at(pane(page, "aaaaaaaa"), 0.05, 0.5))
        for target, said in (
            (at(pane(page, "aaaaaaaa"), 0.05, 0.5), "Split left"),
            (at(pane(page, "aaaaaaaa")), "Swap"),
            (at(area, 0.99, 0.5), "New column right"),
            (at(area, 0.01, 0.5), "New column left"),
        ):
            page.mouse.move(*target, steps=6)
            expect(label).to_have_text(said)
        page.mouse.up()
        tree_is(page, "w-mode", ("h", "inbox", "list"))
        assert abs(ratio(page, "w-mode") - 1 / 3) <= 0.02  # a new column takes its share
        # a tile dropped on the bottom margin: an empty chat across the whole width
        hold(page, at(page.locator('.ws-tile[data-type="chat"]')), at(area, 0.5, 0.99))
        page.mouse.up()
        tree_is(page, "w-mode", ("v", ("h", "inbox", "list"), "chat"))
        expect(page.locator(".ws-emptychat")).to_be_visible()
        page.locator('.ws-mode [data-mode="work"]').click()
        expect(page.locator(".ws-pal")).to_be_hidden()


def test_a_full_workspace_says_so_and_still_swaps(app: App) -> None:
    def column(names: list[dict]) -> dict:
        if len(names) == 1:
            return names[0]
        return split(names[0], column(names[1:]), "v", 1 / len(names))

    leaves = [leaf(f"full{i:04d}", "timeline") for i in range(12)]
    leaves[0] = leaf("full0000", "inbox")
    with opened(app, size={"viewport": {"width": 1600, "height": 1100}}) as (page, _):
        make(page, "w-full", split(column(leaves[:6]), column(leaves[6:])))
        visit(app, page, "w-full")
        expect(page.locator(".wsp")).to_have_count(12)
        page.locator('.ws-mode [data-mode="edit"]').click()
        tile = at(page.locator('.ws-tile[data-type="chat"]'))
        hold(page, tile, at(pane(page, "full0000"), 0.95, 0.5))
        lit(page, 1, 0)
        expect(page.locator(".wsz-prev.full .wsz-lab")).to_have_text(
            "Workspace is full (12 panels)"
        )
        page.mouse.up()
        expect(toast(page, "Workspace is full")).to_be_visible()
        expect(page.locator(".wsp")).to_have_count(12)
        hold(page, head(page, "full0000"), at(pane(page, "full0001")))
        page.mouse.up()
        until(page, lambda: saved(page, "w-full")["root"]["a"]["a"]["id"] == "p-full0001")
        assert str(shape(saved(page, "w-full")["root"])).count("inbox") == 1


def test_a_server_without_workspaces_says_so_calmly(app: App) -> None:
    with opened(app) as (page, _):

        def without(route: Any) -> None:
            response = route.fetch()
            body = response.text().replace('"workspaces":true', '"workspaces":false')
            route.fulfill(response=response, body=body)

        asked: list[str] = []
        page.on("request", lambda r: "/api/workspaces" in r.url and asked.append(r.url))
        page.route("**/app/workspaces", without)
        page.goto(app.url + "app/workspaces")
        expect(page.locator("main")).to_contain_text("Workspaces")
        page.wait_for_timeout(500)
        expect(page.locator(".ws-page")).to_have_count(0)
        assert asked == []


def test_a_second_tab_of_the_same_browser_takes_the_change(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-tabs", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-tabs")
        other = page.context.new_page()  # the same device
        other.goto(f"{app.url}app/workspaces/w-tabs")
        expect(other.locator(".wsp")).to_have_count(2)
        pane(page, "aaaaaaaa").locator("[data-act=close]").click()
        expect(other.locator(".wsp")).to_have_count(1)
        expect(toast(page, "another device")).to_have_count(0)
        other.close()


# every toast the page showed, also one that is gone again
_TOASTS = """window.__toasts = [];
new MutationObserver((changes) => {
  for (const change of changes) for (const node of change.addedNodes) {
    if (node.classList?.contains('toast')) window.__toasts.push(node.textContent);
  }
}).observe(document, { childList: true, subtree: true });"""


# the last save of a page that goes does not land: too large for the browser, or no network
_NO_KEEPALIVE = """const sent = window.fetch;
window.fetch = (url, init) =>
  init?.keepalive ? Promise.reject(new TypeError('not sent')) : sent(url, init);"""


def test_a_change_whose_save_was_still_out_when_the_page_went_is_saved_at_the_next_start(
    app: App,
) -> None:
    with opened(app) as (page, _):
        page.add_init_script(_NO_KEEPALIVE)
        make(page, "w-gone", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-gone")
        out: list[Any] = []

        def never(route: Any) -> None:  # the save leaves and is never answered
            if route.request.method == "POST":
                out.append(route)
            else:
                route.continue_()

        page.route("**/api/workspaces/w-gone", never)
        pane(page, "aaaaaaaa").locator("[data-act=close]").click()
        page.wait_for_timeout(1500)
        assert out, "the save went out"
        page.goto(f"{app.url}static/favicon.svg")  # away from the app, on its own origin
        for route in out:
            route.abort()
        page.unroute("**/api/workspaces/w-gone", never)
        assert saved(page, "w-gone")["root"]["type"] == "split", "nothing landed"
        page.add_init_script(_TOASTS)
        visit(app, page, "w-gone")
        until(page, lambda: saved(page, "w-gone")["root"]["type"] == "panel")
        assert any("saved now" in text for text in page.evaluate("window.__toasts"))


def test_the_panes_show_only_once_their_styles_are_there(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-styled", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        held: list[Any] = []

        def slow(route: Any) -> None:  # the style sheet of the panes is late
            held.append(route)

        page.route("**/css/workspaces.css", slow)
        page.goto(f"{app.url}app/workspaces/w-styled")
        page.locator(".wsp").first.wait_for(state="attached")
        until(page, lambda: held)
        assert page.locator(".ws-area").evaluate("e => getComputedStyle(e).visibility") == "hidden"
        held[0].continue_()
        expect(page.locator(".wsp").first).to_be_visible()
