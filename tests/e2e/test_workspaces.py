"""The workspaces page: dragging, edit mode, keys, the switcher, other devices and small screens."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from playwright.sync_api import expect

from agentctl_core.auth.pairing import Pairing
from agentctl_core.testing import browser
from agentctl_core.web.cmd import new_pairing
from agentctl_core.web.fixture import agent_refs

from .conftest import (
    _IN_FLIGHT,
    App,
    _served,
    by_rank,
    get,
    mouse_drag,
    post,
    sheet,
    toast,
    touch_drag,
    wait_idle,
)
from .test_login import host_paths

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module

WIDE = {"viewport": {"width": 1280, "height": 800}}
TABLET = {"viewport": {"width": 1024, "height": 768}, "has_touch": True}
# elements that show where a drop would land
LIT = """() => ({
  zone: [...document.querySelectorAll('.wsz-prev')].filter(e => e.checkVisibility()).length,
  gutter: document.querySelectorAll('.ws-gut.on').length,
})"""


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:
    """One server for the module: every test makes the workspaces it changes."""
    home = tmp_path_factory.mktemp("ws") / "actl"
    with _served({"ACTL_HOME": str(home), "ACTL_HOST_NAME": "box1"}) as served:
        yield served


def link(app: App, role: str = "owner") -> str:
    """A pairing link of its own for every browser: each one works once."""
    made = new_pairing(Pairing(host_paths(app)), app.url.rstrip("/"), name="", role=role)
    return made["link"]


@contextmanager
def opened(app: App, role: str = "owner", **more: Any) -> Iterator[tuple[Any, Any]]:
    with app.page(link=link(app, role), **{"size": WIDE, **more}) as found:
        yield found


def leaf(pid: str, panel: str = "list", **state: Any) -> dict[str, Any]:
    return {"type": "panel", "id": f"p-{pid}", "panel": panel, "state": state}


def chat(pid: str, ref: str | None = None, **state: Any) -> dict[str, Any]:
    return leaf(pid, "chat", ref=ref, **state)


def split(a: dict, b: dict, direction: str = "h", ratio: float = 0.5) -> dict[str, Any]:
    return {"type": "split", "dir": direction, "ratio": ratio, "a": a, "b": b}


def make(page: Any, wid: str, root: dict[str, Any]) -> None:
    body = {"name": wid[2:].title(), "root": root, "expect_rev": 0}
    post(page, f"/api/workspaces/{wid}", body)


def visit(app: App, page: Any, wid: str) -> None:
    page.goto(f"{app.url}app/workspaces/{wid}")
    page.locator(".wsp").first.wait_for()
    wait_idle(page)


def saved(page: Any, wid: str) -> dict[str, Any]:
    found = {w["id"]: w for w in get(page, "/api/workspaces")["workspaces"]}
    return found[wid]


def until(page: Any, check: Callable[[], bool]) -> None:
    """Saving waits a moment after the last change: ask until it is there."""
    for _ in range(50):
        if check():
            return
        page.wait_for_timeout(100)
    assert check()


def shape(node: dict[str, Any]) -> Any:
    """A tree as nested tuples of panel types, with the chats' agents."""
    if node.get("type") == "split":
        return (node["dir"], shape(node["a"]), shape(node["b"]))
    ref = node["state"].get("ref")
    return f"{node['panel']}:{ref}" if ref else node["panel"]


def tree_is(page: Any, wid: str, expected: Any) -> None:
    until(page, lambda: shape(saved(page, wid)["root"]) == expected)


def pane(page: Any, pid: str) -> Any:
    return page.locator(f'section.wsp[data-pid="p-{pid}"]')


def at(locator: Any, fx: float = 0.5, fy: float = 0.5) -> tuple[float, float]:
    box = locator.bounding_box()
    return box["x"] + box["width"] * fx, box["y"] + box["height"] * fy


def head(page: Any, pid: str) -> tuple[float, float]:
    return at(pane(page, pid).locator(".wsp-t"))


def posts(page: Any) -> list[str]:
    seen: list[str] = []
    page.on(
        "request",
        lambda r: r.method == "POST" and "/api/workspaces" in r.url and seen.append(r.url),
    )
    return seen


def hold(page: Any, source: tuple[float, float], target: tuple[float, float]) -> None:
    page.mouse.move(*source)
    page.mouse.down()
    page.mouse.move(*target, steps=8)


def lit(page: Any, zone: int, gutter: int) -> None:
    page.wait_for_function(
        f"() => {{ const n = ({LIT})(); return n.zone === {zone} && n.gutter === {gutter}; }}"
    )


def test_the_first_entry_makes_main_and_clicks_go_to_the_follow_chat(app: App) -> None:
    refs = agent_refs()
    with opened(app) as (page, _):
        for old in get(page, "/api/workspaces")["workspaces"]:
            post(page, f"/api/workspaces/{old['id']}/delete", {"expect_rev": old["rev"]})
        page.goto(app.url + "app/agents/" + refs["long"])
        page.locator(".turn").first.wait_for()
        for key in ("g", "w"):
            page.keyboard.press(key)
        expect(page.locator(".wsp")).to_have_count(2)
        expect(page.locator(".ws-pick")).to_have_text("Main")
        wid = get(page, "/api/workspaces")["workspaces"][0]["id"]
        page.wait_for_url(f"**/app/workspaces/{wid}")
        tree_is(page, wid, ("h", "list", f"chat:{refs['long']}"))
        ranked = page.locator('.wsp button[aria-label="By rank"]')
        if ranked.get_attribute("aria-pressed") != "true":
            ranked.click()
        card = page.locator(f'.wsp .card[data-ref="{refs["unseen"]}"]')
        card.click()
        tree_is(page, wid, ("h", "list", f"chat:{refs['unseen']}"))
        assert page.url.endswith(wid)
        # Shift opens beside, in a chat that stays on its agent
        page.locator(f'.wsp .card[data-ref="{refs["stream"]}"]').click(modifiers=["Shift"])
        expect(page.locator('.wsp[data-type="chat"]')).to_have_count(2)


def test_headers_and_the_grip_move_panes_and_a_drop_on_itself_saves_nothing(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-move", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-move")
        sent = posts(page)
        hold(page, head(page, "aaaaaaaa"), at(pane(page, "aaaaaaaa"), 0.5, 0.7))
        lit(page, 0, 0)
        page.mouse.up()
        hold(page, head(page, "aaaaaaaa"), at(pane(page, "bbbbbbbb"), 0.5, 0.9))
        lit(page, 1, 0)
        page.keyboard.press("Escape")
        lit(page, 0, 0)
        page.mouse.up()
        page.wait_for_timeout(1300)
        assert sent == []
        grip = pane(page, "bbbbbbbb").locator("[data-act=grip]")
        mouse_drag(page, grip, at(pane(page, "aaaaaaaa"), 0.05, 0.5))
        tree_is(page, "w-move", ("h", "chat", "list"))
        mouse_drag(page, head(page, "bbbbbbbb"), at(pane(page, "aaaaaaaa")))
        tree_is(page, "w-move", ("h", "list", "chat"))


def test_edit_mode_takes_a_tile_into_the_margin_and_lights_one_place(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-edit", split(leaf("aaaaaaaa"), chat("bbbbbbbb"), "v"))
        visit(app, page, "w-edit")
        expect(page.locator(".ws-pal")).to_be_hidden()
        page.keyboard.press("Control+b")
        expect(page.locator(".ws-prefix")).to_be_visible()
        page.keyboard.press("e")
        expect(page.locator('.ws-mode [data-mode="edit"]')).to_have_attribute(
            "aria-pressed", "true"
        )
        tile = at(page.locator('.ws-tile[data-type="timeline"]'))
        hold(page, tile, at(page.locator(".ws-area"), 0.99, 0.5))
        lit(page, 1, 1)
        page.mouse.move(*at(pane(page, "aaaaaaaa")), steps=4)
        page.mouse.move(*at(pane(page, "aaaaaaaa"), 0.05, 0.5), steps=4)
        lit(page, 1, 0)
        page.mouse.move(*at(page.locator(".ws-bar")), steps=4)
        lit(page, 0, 0)
        page.mouse.move(*at(page.locator(".ws-area"), 0.99, 0.5), steps=4)
        page.mouse.up()
        tree_is(page, "w-edit", ("h", ("v", "list", "chat"), "timeline"))
        lit(page, 0, 0)
        # a plain click on a tile adds beside the focused pane
        page.locator('.ws-tile[data-type="inbox"]').click()
        expect(page.locator(".wsp")).to_have_count(4)
        page.keyboard.press("Control+b")
        page.keyboard.press("e")
        expect(page.locator(".ws-pal")).to_be_hidden()


def test_an_agent_dropped_on_a_chat_replaces_it_and_only_the_box_takes_a_mention(app: App) -> None:
    refs = agent_refs()
    with opened(app) as (page, _):
        make(page, "w-drop", split(leaf("aaaaaaaa"), chat("bbbbbbbb", refs["long"]), ratio=0.34))
        visit(app, page, "w-drop")
        talk = pane(page, "bbbbbbbb")
        box = talk.locator(".composer textarea")
        expect(talk.locator(".turn").first).to_be_visible()
        by_rank(page)
        wait_idle(page)
        card = page.locator(f'.wsp .card[data-ref="{refs["unseen"]}"]')
        card.scroll_into_view_if_needed()  # an agent that was looked at ranks further down
        hold(page, at(card), at(box))
        expect(talk.locator(".chat-composer")).to_have_class("chat-composer drop-over")
        page.mouse.up()
        expect(box).not_to_have_value("")
        assert shape(saved(page, "w-drop")["root"]) == ("h", "list", f"chat:{refs['long']}")
        card.scroll_into_view_if_needed()
        mouse_drag(page, card, at(talk, 0.5, 0.45))
        tree_is(page, "w-drop", ("h", "list", f"chat:{refs['unseen']}"))
        other = page.locator(f'.wsp .card[data-ref="{refs["stream"]}"]')
        other.scroll_into_view_if_needed()
        mouse_drag(page, other, at(talk, 0.04, 0.5))
        tree_is(
            page, "w-drop", ("h", "list", ("h", f"chat:{refs['stream']}", f"chat:{refs['unseen']}"))
        )


def test_a_graph_keeps_its_own_drops_in_work_mode_only(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-graph", split(leaf("aaaaaaaa", "graph"), chat("bbbbbbbb"), ratio=0.6))
        visit(app, page, "w-graph")
        refs = agent_refs()
        node = page.locator(f'.wsp .graph-svg [data-ref="{refs["long"]}"]')
        node.wait_for()
        page.wait_for_timeout(600)
        before = shape(saved(page, "w-graph")["root"])
        hold(page, at(node), at(pane(page, "aaaaaaaa"), 0.1, 0.9))
        lit(page, 0, 0)
        page.keyboard.press("Escape")
        page.mouse.up()
        assert shape(saved(page, "w-graph")["root"]) == before
        node.click(modifiers=["Shift"])
        expect(page.locator('.wsp[data-type="chat"]')).to_have_count(2)
        # the chat beside is closed again: the one that stayed empty takes the next drop
        page.locator('.wsp[data-type="chat"] [data-act=close]').last.click()
        expect(page.locator('.wsp[data-type="chat"]')).to_have_count(1)
        page.wait_for_timeout(600)
        page.locator('.ws-mode [data-mode="edit"]').click()
        page.wait_for_timeout(600)
        hold(page, at(node), at(page.locator('.wsp[data-type="chat"]')))
        lit(page, 1, 0)
        expect(page.locator(".qzones")).to_be_hidden()
        page.mouse.up()
        tree_is(page, "w-graph", ("h", "graph", f"chat:{refs['long']}"))


def test_a_gone_agent_offers_two_ways_and_a_handed_off_one_is_followed(app: App) -> None:
    refs = agent_refs()
    with opened(app) as (page, watch):
        watch.allow(r"404")  # asking for an agent that is not there
        pair = split(chat("aaaaaaaa", "box1/claude-nobody"), chat("bbbbbbbb", "box1/claude-nobody"))
        make(page, "w-gone", split(pair, chat("cccccccc", refs["handoff"])))
        visit(app, page, "w-gone")
        expect(page.locator(".ws-gone")).to_have_count(2)
        pane(page, "aaaaaaaa").get_by_role("button", name="Choose another agent").click()
        expect(pane(page, "aaaaaaaa").locator(".ws-emptychat")).to_be_visible()
        pane(page, "bbbbbbbb").get_by_role("button", name="Close panel").click()
        expect(page.locator(".wsp")).to_have_count(2)
        toast(page, "Panel closed").get_by_role("button", name="Undo").click()
        expect(page.locator(".wsp")).to_have_count(3)
        # an agent that handed off is followed once it is dead, not while it only idles
        expect(toast(page, "Followed handoff")).to_have_count(0)
        since = get(page, f"/api/agents/{refs['handoff']}")["card"]["state_since"]
        post(page, f"/api/agents/{refs['handoff']}/kill", {"expect_since": since, "confirm": True})
        expect(toast(page, "Followed handoff")).to_be_visible()
        until(page, lambda: refs["unseen"] in str(saved(page, "w-gone")["root"]))


def test_the_keys_work_from_inside_a_message_box(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-keys", split(leaf("aaaaaaaa"), chat("bbbbbbbb", agent_refs()["long"])))
        visit(app, page, "w-keys")
        box = pane(page, "bbbbbbbb").locator(".composer textarea")
        box.click()
        for key in ("Control+b", "h"):
            page.keyboard.press(key)
        expect(pane(page, "aaaaaaaa")).to_have_class("wsp focus")
        expect(box).not_to_be_focused()
        expect(box).to_have_value("")
        for key in ("Control+b", "Shift+L"):
            page.keyboard.press(key)
        tree_is(page, "w-keys", ("h", f"chat:{agent_refs()['long']}", "list"))
        for key in ("Control+b", "v"):
            page.keyboard.press(key)
        sheet(page).locator('.ws-choice[data-type="timeline"]').click()
        expect(page.locator(".wsp")).to_have_count(3)
        for key in ("Control+b", "x"):
            page.keyboard.press(key)
        expect(page.locator(".wsp")).to_have_count(2)
        for key in ("Control+b", "?"):
            page.keyboard.press(key)
        expect(sheet(page).locator(".ws-keys")).to_contain_text("Ctrl-b e")
        page.keyboard.press("Escape")
        page.keyboard.press("Control+b")
        page.keyboard.press("c")
        page.wait_for_url("**/app/agents**")


def test_two_devices_keep_up_and_one_that_can_only_look_saves_nothing(app: App) -> None:
    with opened(app) as (page, watch):
        watch.allow(r"409")  # the change that is laid over another
        make(page, "w-both", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-both")
        other = page.context.browser.new_context(**WIDE)
        look = other.new_page()
        look.add_init_script(_IN_FLIGHT)
        app.watches.append(browser.watch_console(look))
        browser.paired_page(app.server, look, link(app, "viewer"))
        visit(app, look, "w-both")
        sent = posts(look)
        expect(look.locator(".ws-mode")).to_be_hidden()
        expect(look.locator(".wsp-h [data-act=split-h]")).to_have_count(0)
        pane(page, "aaaaaaaa").locator("[data-act=close]").click()
        expect(look.locator(".wsp")).to_have_count(1)
        look.keyboard.press("Control+b")
        look.keyboard.press("x")
        look.wait_for_timeout(1300)
        expect(look.locator(".wsp")).to_have_count(1)
        hold(look, at(look.locator(".wsp-t")), at(look.locator(".wsp"), 0.05, 0.5))
        lit(look, 0, 0)
        look.mouse.up()
        assert sent == []
        # a change made before the page saves its own: both are kept
        old = saved(page, "w-both")
        page.locator(".wsp [data-act=split-v]").click()
        sheet(page).locator('.ws-choice[data-type="timeline"]').click()
        body = {"name": "Renamed", "root": old["root"], "expect_rev": old["rev"]}
        post(page, "/api/workspaces/w-both", body)
        until(page, lambda: "timeline" in str(saved(page, "w-both")["root"]))
        assert saved(page, "w-both")["name"] == "Renamed"
        expect(look.locator(".ws-pick")).to_contain_text("Renamed")
        old = saved(page, "w-both")
        post(page, "/api/workspaces/w-both/delete", {"expect_rev": old["rev"]})
        expect(toast(look, "deleted on another device")).to_be_visible()
        other.close()


def test_a_phone_shows_one_pane_and_a_tab_for_each(app: App) -> None:
    with opened(app, size=browser.PHONE) as (page, _):
        make(page, "w-phone", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-phone")
        expect(page.locator(".wsp:visible")).to_have_count(1)
        expect(page.locator(".ws-mode")).to_be_hidden()
        expect(page.locator(".ws-pal")).to_be_hidden()
        expect(page.locator(".wsd, .wsp-h [data-act=split-h]")).to_have_count(0)
        assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
        tabs = page.locator(".ws-tabs [role=tab]")
        tabs.nth(1).tap()
        expect(pane(page, "bbbbbbbb")).to_be_visible()
        page.reload()
        expect(pane(page, "bbbbbbbb")).to_be_visible()
        pane(page, "bbbbbbbb").get_by_role("button", name="Choose an agent").tap()
        sheet(page).locator(".ws-agents .ws-choice").first.tap()
        expect(pane(page, "bbbbbbbb").locator(".composer textarea")).to_be_visible()
        page.locator(".ws-tabs button").last.tap()
        sheet(page).locator('.ws-choice[data-type="timeline"]').tap()
        expect(page.locator(".wsp:visible")).to_have_attribute("data-type", "timeline")
        until(page, lambda: "timeline" in str(saved(page, "w-phone")["root"]))


def test_the_switcher_makes_renames_orders_and_deletes(app: App) -> None:
    with opened(app) as (page, _):
        make(page, "w-first", leaf("aaaaaaaa"))
        visit(app, page, "w-first")
        page.locator(".ws-pick").click()
        rows = sheet(page).locator(".ws-row")
        expect(rows.first).to_be_visible()
        count = rows.count()
        sheet(page).get_by_role("button", name="Copy", exact=False).click()
        expect(page.locator(".ws-pick")).to_contain_text("Workspace ")
        page.locator(".ws-pick").click()
        expect(rows).to_have_count(count + 1)
        made = rows.last
        made.get_by_role("button", name="Rename").click()
        page.keyboard.type("Second")
        page.keyboard.press("Enter")
        expect(page.locator(".ws-pick")).to_have_text("Second")
        made = sheet(page).locator(".ws-row", has_text="Second")
        made.get_by_role("button", name="Up").click()
        expect(rows.nth(count - 1)).to_contain_text("Second")
        page.keyboard.press("Escape")
        second = get(page, "/api/workspaces")["workspaces"][1]["id"]
        for key in ("Control+b", "2"):
            page.keyboard.press(key)
        page.wait_for_url(f"**/app/workspaces/{second}")
        page.locator(".ws-pick").click()
        made.get_by_role("button", name="Delete").click()
        page.get_by_role("button", name="Delete", exact=True).last.click()
        expect(page.locator(".ws-pick")).not_to_have_text("Second")
        names = [w["name"] for w in get(page, "/api/workspaces")["workspaces"]]
        assert "Second" not in names
        # the palette word opens the switcher of a page that was not loaded yet
        page.goto(app.url + "app/agents")
        page.locator(".list").first.wait_for()
        page.keyboard.press(":")
        page.locator(".palette input").fill("workspaces")
        page.keyboard.press("Enter")
        expect(sheet(page).locator(".ws-row").first).to_be_visible()


def test_a_tablet_drags_headers_and_taps_tiles_with_a_finger(app: App) -> None:
    with opened(app, size=TABLET) as (page, _):
        make(page, "w-touch", split(leaf("aaaaaaaa"), chat("bbbbbbbb")))
        visit(app, page, "w-touch")
        touch_drag(page, head(page, "aaaaaaaa"), at(pane(page, "bbbbbbbb"), 0.95, 0.5))
        tree_is(page, "w-touch", ("h", "chat", "list"))
        page.locator('.ws-mode [data-mode="edit"]').tap()
        page.locator('.ws-tile[data-type="timeline"]').tap()
        expect(page.locator(".wsp")).to_have_count(3)
        strip = page.locator(".ws-pal")
        x, y = at(strip, 0.9, 0.5)
        touch_drag(page, (x, y), (x - 300, y))
        assert page.locator(".wsp").count() == 3
