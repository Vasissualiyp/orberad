"""Agents in workspaces: clicks and drags to chats, the follow chat, several chats and lists."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from agentctl_core.testing import browser
from agentctl_core.web.fixture import agent_refs

from . import test_workspaces
from .conftest import App, by_rank, mouse_drag, post, retry, step, toast, wait_idle
from .test_workspaces import (
    at,
    chat,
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


def node(page: Any, ref: str) -> Any:
    return page.locator(f'.wsp .graph-svg [data-ref="{ref}"]')


def card(page: Any, ref: str, pid: str | None = None) -> Any:
    holder = pane(page, pid) if pid else page.locator(".wsp")
    found = holder.locator(f'.card[data-ref="{ref}"]')
    found.scroll_into_view_if_needed()
    return found


def menu(page: Any, pid: str, item: str) -> None:
    pane(page, pid).locator(".wsp-h").click(button="right", position={"x": 40, "y": 12})
    page.get_by_role("menuitem", name=item).click()


def mode(page: Any, name: str) -> None:
    page.locator(f'.ws-mode [data-mode="{name}"]').click()
    page.wait_for_timeout(600)  # the graph moves into its new room


def watched(page: Any) -> list[str]:
    """The agents the server was last told to send the turns of."""
    seen: list[str] = []

    def note(request: Any) -> None:
        if request.url.endswith("/api/watch"):
            seen[:] = request.post_data_json["agents"]

    page.on("request", note)
    return seen


def test_clicks_in_the_graph_go_to_the_follow_chat_and_a_pinned_one_stays(app: App) -> None:
    refs = agent_refs()
    a, b, c = refs["long"], refs["unseen"], refs["stream"]
    with opened(app) as (page, _):
        root = split(
            leaf("aaaaaaaa", "graph"),
            split(chat("bbbbbbbb", mode="follow"), chat("cccccccc", c), "v"),
            ratio=0.6,
        )
        make(page, "w-follow", root)
        visit(app, page, "w-follow")
        node(page, a).wait_for()
        page.wait_for_timeout(600)
        eye = ".wsp-follow"
        expect(pane(page, "bbbbbbbb").locator(eye)).to_have_count(1)
        expect(pane(page, "cccccccc").locator(eye)).to_have_count(0)
        for ref in (a, b):
            node(page, ref).click()
            tree_is(page, "w-follow", ("h", "graph", ("v", f"chat:{ref}", f"chat:{c}")))
        node(page, c).click()  # shown already: its pane is focused, nothing moves
        expect(pane(page, "cccccccc")).to_have_class("wsp focus")
        tree_is(page, "w-follow", ("h", "graph", ("v", f"chat:{b}", f"chat:{c}")))
        # one follow chat at most; the one it moves from keeps its agent
        menu(page, "cccccccc", "Follow the agent I click")
        expect(pane(page, "cccccccc").locator(eye)).to_have_count(1)
        expect(pane(page, "bbbbbbbb").locator(eye)).to_have_count(0)
        node(page, a).click()
        tree_is(page, "w-follow", ("h", "graph", ("v", f"chat:{b}", f"chat:{a}")))
        menu(page, "cccccccc", "Follow the agent I click")
        expect(page.locator(eye)).to_have_count(0)
        node(page, c).click()
        expect(toast(page, "No agent-view pane")).to_be_visible()
        assert shape(saved(page, "w-follow")["root"])[2] == ("v", f"chat:{b}", f"chat:{a}")
        # the Agent view tile makes an empty chat that follows
        mode(page, "edit")
        page.locator(".ws-tile", has_text="Agent view").click()
        expect(page.locator(eye)).to_have_count(1)
        expect(page.locator(".ws-emptychat")).to_have_count(1)
        mode(page, "work")


def test_drags_from_a_list_and_the_graph_make_chats_in_edit_mode(app: App) -> None:
    refs = agent_refs()
    a, b, c = refs["long"], refs["unseen"], refs["stream"]
    with opened(app, size={"viewport": {"width": 1600, "height": 1000}}) as (page, _):
        make(page, "w-drags", split(leaf("aaaaaaaa", "graph"), leaf("bbbbbbbb"), ratio=0.65))
        visit(app, page, "w-drags")
        node(page, a).wait_for()
        by_rank(page)
        grouped: list[str] = []
        page.on("request", lambda r: "/api/groups" in r.url and grouped.append(r.url))
        mode(page, "edit")
        graph = pane(page, "aaaaaaaa")
        # a card on the graph's edge: a chat of its own there; on its middle: nothing
        mouse_drag(page, card(page, a), at(graph, 0.93, 0.5))
        tree_is(page, "w-drags", ("h", ("h", "graph", f"chat:{a}"), "list"))
        mouse_drag(page, card(page, b), at(graph))
        page.wait_for_timeout(1300)
        expect(page.locator(".wsp")).to_have_count(3)
        mouse_drag(page, card(page, b), at(page.locator(".ws-area"), 0.5, 0.99))
        tree_is(page, "w-drags", ("v", ("h", ("h", "graph", f"chat:{a}"), "list"), f"chat:{b}"))
        page.wait_for_timeout(600)
        # a node of the graph: the middle of its own pane only carries it, an edge makes a chat
        hold(page, at(node(page, c)), at(graph))
        lit(page, 0, 0)
        expect(page.locator(".qzones")).to_be_hidden()
        page.mouse.move(*at(graph, 0.04, 0.5), steps=6)
        lit(page, 1, 0)
        page.mouse.up()
        expect(page.locator(".wsp")).to_have_count(5)
        until(page, lambda: c in str(saved(page, "w-drags")["root"]))
        assert grouped == []


def test_a_node_dropped_on_another_pane_works_in_work_mode_too(app: App) -> None:
    refs = agent_refs()
    a, b = refs["long"], refs["unseen"]
    with opened(app) as (page, _):
        make(page, "w-node", split(leaf("aaaaaaaa", "graph"), leaf("bbbbbbbb", "inbox")))
        visit(app, page, "w-node")
        node(page, a).wait_for()
        page.wait_for_timeout(600)
        hold(page, at(node(page, a)), at(pane(page, "bbbbbbbb"), 0.05, 0.5))
        lit(page, 1, 0)
        page.mouse.up()
        tree_is(page, "w-node", ("h", "graph", ("h", f"chat:{a}", "inbox")))
        page.wait_for_timeout(600)
        target = page.locator('.wsp[data-type="chat"]')
        hold(page, at(node(page, b)), at(target))
        # which agent a node carries is known only at the drop: true either way
        expect(page.locator(".wsz-prev .wsz-lab")).to_have_text("Show here")
        page.mouse.up()
        tree_is(page, "w-node", ("h", "graph", ("h", f"chat:{b}", "inbox")))


def test_two_chats_live_side_by_side(app: App) -> None:
    refs = agent_refs()
    a, b = refs["long"], refs["unseen"]
    with opened(app) as (page, watch):
        watch.allow(r"(?i)events|ERR_|connection|interrupted|Failed to load")
        watching = watched(page)
        make(page, "w-two", split(chat("aaaaaaaa", a), chat("bbbbbbbb", b)))
        visit(app, page, "w-two")
        left, right = pane(page, "aaaaaaaa"), pane(page, "bbbbbbbb")
        for held, text in ((left, "to the first"), (right, "to the second")):
            box = held.locator(".composer textarea")
            box.fill(text)
            box.press("Enter")
            expect(held.locator(".turn.user").filter(has_text=text)).to_have_count(1)
            step(page, seconds=10)
            expect(held.locator(".turns")).to_contain_text(f"reply: {text}")
        expect(left.locator(".turns")).not_to_contain_text("to the second")
        expect(right.locator(".turns")).not_to_contain_text("to the first")
        until(page, lambda: {a, b} <= set(watching))
        # the key for writing goes to the chat that was pressed last
        for held in (left, right):
            held.locator(".wsp-t").click()
            page.keyboard.press("i")
            expect(held.locator(".composer textarea")).to_be_focused()
            held.locator(".composer textarea").evaluate("e => e.blur()")
        # a screen is followed only in the chat that is at work
        right.get_by_role("tab", name="Screen").click()
        left.locator(".wsp-t").click()
        expect(right.locator(".screen-note")).to_contain_text("Focus this panel")
        post(page, "/api/x/fixture/streams/drop", {})
        retry(page)
        until(page, lambda: {a, b} <= set(watching))
        # emptying one chat leaves the other live and stops the watching of its agent
        right.locator(".wsp-h").click(button="right", position={"x": 40, "y": 12})
        page.get_by_role("menuitem", name="Clear agent").click()
        expect(right.locator(".ws-emptychat")).to_be_visible()
        until(page, lambda: a in watching and b not in watching)
        box = left.locator(".composer textarea")
        box.fill("still here")
        box.press("Enter")
        expect(left.locator(".turn.user").filter(has_text="still here")).to_have_count(1)
        step(page, seconds=10)
        expect(left.locator(".turns")).to_contain_text("reply: still here")


def test_each_pane_keeps_its_own_filter_tab_and_view(app: App) -> None:
    refs = agent_refs()
    with opened(app, size={"viewport": {"width": 1600, "height": 900}}) as (page, _):
        root = split(
            split(leaf("aaaaaaaa"), leaf("bbbbbbbb")),
            split(chat("cccccccc", refs["long"]), leaf("dddddddd", "graph")),
        )
        make(page, "w-kept", root)
        visit(app, page, "w-kept")
        first, second = pane(page, "aaaaaaaa"), pane(page, "bbbbbbbb")
        expect(first.locator(".card").first).to_be_visible()
        all_cards = first.locator(".card").count()
        first.get_by_role("combobox", name="Filter").fill("state:working")
        second.get_by_role("combobox", name="Filter").fill("zzz-nothing")
        expect(second.locator(".card")).to_have_count(0)
        some = first.locator(".card").count()
        assert 0 < some < all_cards
        pane(page, "cccccccc").get_by_role("tab", name="Screen").click()
        graph = pane(page, "dddddddd").locator(".graph-svg")
        world = graph.locator(":scope > g").first
        page.wait_for_timeout(600)
        page.mouse.move(*at(graph))
        page.mouse.wheel(0, -300)
        page.wait_for_timeout(600)
        zoomed = world.get_attribute("transform")
        until(page, lambda: "'view'" in str(saved(page, "w-kept")["root"]))
        page.reload()
        expect(second.get_by_role("combobox", name="Filter")).to_have_value("zzz-nothing")
        expect(second.locator(".card")).to_have_count(0)
        expect(first.locator(".card")).to_have_count(some)
        expect(pane(page, "cccccccc").get_by_role("tab", name="Screen")).to_have_attribute(
            "aria-selected", "true"
        )
        expect(world).to_have_attribute("transform", zoomed)
        # the pane keeps its words: nothing of a pane is left in the tab for when it is gone
        assert page.evaluate("Object.keys(sessionStorage).filter(k => k.includes('.ws.'))") == []
        # a filter by group names the pane
        first.get_by_role("combobox", name="Filter").fill("group:anything")
        expect(first.locator(".wsp-t")).to_have_text("Agents · anything")


def test_other_pages_leave_the_workspace_as_it_was(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-away", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-away")
        sent = posts(page)
        page.locator(".wsp").first.click(position={"x": 5, "y": 100})
        for key in ("g", "i"):
            page.keyboard.press(key)
        page.wait_for_url("**/app/inbox**")
        expect(page.locator(".ws-page")).to_be_hidden()
        for key in ("g", "w"):
            page.keyboard.press(key)
        page.wait_for_url("**/app/workspaces/w-away")
        expect(page.locator(".wsp")).to_have_count(2)
        page.wait_for_timeout(1300)
        assert sent == []


def test_a_phone_leaves_by_its_ribbon_and_comes_back(app: App) -> None:
    with opened(app, size=browser.PHONE) as (page, _):
        make(page, "w-ribbon", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-ribbon")
        for slot, address in (("fleet", "**/app/agents**"), ("inbox", "**/app/inbox**")):
            page.locator(f'.ribbon [data-slot="{slot}"]').tap()
            page.wait_for_url(address)
            expect(page.locator(".ws-page")).to_be_hidden()
            page.go_back()
            page.wait_for_url("**/app/workspaces/w-ribbon")
            expect(page.locator(".wsp:visible")).to_have_count(1)
            wait_idle(page)
