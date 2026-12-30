"""A plugin's docks and status items on every page, and a setting it keeps to the config files."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from orberad.web.fixture import agent_refs

from .test_seams_browser import SIZES, paired

ENTRIES = "sample_ext.g:CONTRIBUTOR"


def origin(page) -> str:
    return page.url.split("/app/", 1)[0]


def box(found) -> dict:
    rect = found.bounding_box()
    assert rect, "it is not on the screen"
    return rect


def apart(one: dict, other: dict) -> bool:
    return (
        one["x"] + one["width"] <= other["x"] + 0.5
        or other["x"] + other["width"] <= one["x"] + 0.5
        or one["y"] + one["height"] <= other["y"] + 0.5
        or other["y"] + other["height"] <= one["y"] + 0.5
    )


@pytest.mark.parametrize("size", SIZES)
def test_a_status_item_is_on_every_page_and_covers_nothing(size: str) -> None:
    ref = agent_refs()["long"]
    with paired(size, ENTRIES) as page:
        record = page.get_by_role("button", name="Record")
        status = page.locator(".shell-status")
        for path in ("agents", "workspaces", "settings", f"agents/{ref}"):
            page.goto(f"{origin(page)}/app/{path}")
            expect(record).to_be_visible()
        if size == "desktop":
            page.goto(f"{origin(page)}/app/agents")
            page.get_by_role("radio", name="Graph").or_(
                page.get_by_role("button", name="Graph")
            ).first.click()
            expect(page.locator(".graph-svg")).to_be_visible()
            expect(record).to_be_visible()
            assert box(record)["x"] + box(record)["width"] <= 57, "inside the rail's column"
            page.goto(f"{origin(page)}/app/agents/{ref}")
        composer = page.locator("[data-composer]")
        expect(composer).to_be_visible()
        record.click()
        stop = status.get_by_role("button", name="Stop")
        expect(stop).to_be_visible()
        assert apart(box(status), box(composer))
        if size == "phone":
            ribbon = page.locator(".ribbon")
            assert apart(box(status), box(ribbon))
            assert box(status)["y"] + box(status)["height"] <= box(ribbon)["y"] + 0.5
            page.evaluate("async () => (await import('@orberad/sdk')).ui.toast('A toast')")
            toast = page.locator(".toast").filter(has_text="A toast")
            expect(toast).to_be_visible()
            assert apart(box(status), box(toast))
            # as with the on-screen keyboard open
            composer.tap()
            page.set_viewport_size({"width": 390, "height": 500})
            expect(ribbon).to_be_hidden()
            expect(composer).to_be_in_viewport(ratio=1)
            expect(stop).to_be_in_viewport(ratio=1)
            assert apart(box(status), box(composer))
            # outside a chat a toast stands at the bottom, over the bar and not on it
            composer.evaluate("e => e.blur()")
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(f"{origin(page)}/app/agents")
            record.click()
            page.evaluate("async () => (await import('@orberad/sdk')).ui.toast('A toast')")
            expect(toast).to_be_visible()
            assert box(toast)["y"] + box(toast)["height"] <= box(status)["y"] + 0.5


def test_a_status_place_with_nothing_shown_takes_no_room() -> None:
    with paired("phone", ENTRIES) as page:
        status = page.locator(".shell-status")
        record = page.get_by_role("button", name="Record")
        expect(record).to_be_visible()
        record.evaluate("e => { for (const one of e.parentNode.children) one.hidden = true; }")
        expect(status).to_have_js_property("offsetHeight", 0)


def test_a_dock_stands_beside_the_page() -> None:
    with paired("desktop", ENTRIES) as page:
        outlet = page.locator(".outlet")
        notes = page.get_by_role("button", name="Notes", exact=True)
        expect(notes).to_be_visible()
        # dock.css comes after the tabs: until then the page has not made room for their strip
        page.wait_for_function(
            "() => document.querySelector('.outlet').getBoundingClientRect().right"
            " <= document.querySelector('.dock-tabs').getBoundingClientRect().left + 0.5"
        )
        wide = box(outlet)["width"]
        notes.click()
        dock = page.get_by_role("complementary", name="Notes")
        expect(dock.get_by_role("heading", name="Notes of this dock")).to_be_visible()
        expect(notes).to_have_attribute("aria-expanded", "true")
        assert box(outlet)["width"] == wide - box(dock)["width"]
        expect(dock.locator("[data-sample-where]")).to_have_text("Looking at /app/agents")
        page.locator(".card").first.click()
        expect(dock.locator("[data-sample-where]")).to_contain_text("/app/agents/box")
        # Escape in the dock does not close it
        dock.get_by_role("textbox", name="A note").press("Escape")
        expect(dock).to_be_visible()

        handle = dock.get_by_role("separator", name="Width of Notes")
        before = box(dock)["width"]
        handle.press("ArrowLeft")
        assert box(dock)["width"] == before + 16
        assert page.evaluate("localStorage.getItem('orberad.dock.width')") == str(int(before + 16))

        page.reload()
        expect(dock.get_by_role("heading", name="Notes of this dock")).to_be_visible()
        assert box(dock)["width"] == before + 16
        page.get_by_role("button", name="Broken").click()
        broken = page.get_by_role("complementary", name="Broken")
        expect(broken.get_by_role("alert")).to_have_text("Could not open Broken.")
        expect(dock).to_have_count(0)
        broken.get_by_role("button", name="Close").click()
        expect(broken).to_be_hidden()
        assert box(outlet)["width"] == wide

        page.locator("body").press("c")
        expect(dock.get_by_role("textbox", name="A note")).to_be_focused()
        dock.get_by_role("button", name="Done").click()
        expect(page.locator(".dock")).to_be_hidden()
        expect(notes).to_be_focused()
        assert page.evaluate("sessionStorage.getItem('orberad.dock')") is None


def test_dragging_the_width_of_a_dock_tells_the_window_once() -> None:
    with paired("desktop", ENTRIES) as page:
        page.get_by_role("button", name="Notes", exact=True).click()
        dock = page.get_by_role("complementary", name="Notes")
        handle = dock.get_by_role("separator", name="Width of Notes")
        expect(handle).to_be_visible()
        before = box(dock)["width"]
        page.evaluate(
            "() => { window.__resized = 0;"
            " window.addEventListener('resize', () => { window.__resized += 1; }); }"
        )
        at = box(handle)
        x, y = at["x"] + at["width"] / 2, at["y"] + at["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 4, y)
        first = box(dock)["width"]
        assert first > before
        for step in range(2, 21):
            page.mouse.move(x - 4 * step, y)
        # the page beside it follows on the way
        assert box(dock)["width"] == first + 76
        assert box(page.locator(".outlet"))["x"] + box(page.locator(".outlet"))["width"] <= (
            box(dock)["x"] + 0.5
        )
        assert page.evaluate("window.__resized") == 0
        page.mouse.up()
        page.wait_for_function("window.__resized === 1")
        assert page.evaluate("window.__resized") == 1


def test_a_dock_is_a_page_of_a_phone_and_back_closes_it() -> None:
    ref = agent_refs()["stream"]
    with paired("phone", ENTRIES) as page:
        page.goto(f"{origin(page)}/app/agents/{ref}")
        page.locator(".turn").first.wait_for()
        page.get_by_role("button", name="Back").first.click()
        page.locator(".ribbon").get_by_role("button", name="More").click()
        page.get_by_role("link", name="Notes", exact=True).click()
        page.wait_for_url(re.compile(r"/app/dock/sample-g-notes$"))
        dock = page.get_by_role("region", name="Notes", exact=True)
        expect(dock.get_by_role("heading", name="Notes of this dock")).to_be_visible()
        expect(dock.locator("[data-sample-where]")).to_have_text("Looking at /app/agents")
        expect(page.locator(".card").first).to_be_hidden()
        page.go_back()
        expect(page.locator(".card").first).to_be_visible()
        expect(dock).to_be_hidden()
        assert page.evaluate("window.__ended") == 1
        page.goto(f"{origin(page)}/app/dock/sample-g-notes")
        expect(dock.get_by_role("heading", name="Notes of this dock")).to_be_visible()
        dock.get_by_role("button", name="Back").click()
        expect(page.locator(".card").first).to_be_visible()


def test_a_setting_the_plugin_marked_is_only_shown() -> None:
    with paired("desktop", ENTRIES) as page:
        page.goto(f"{origin(page)}/app/settings")
        address = page.get_by_label("Server address")
        expect(address).to_be_visible()
        expect(address).not_to_be_editable()
        expect(page.get_by_label("Words")).to_be_editable()
        expect(page.get_by_text("Can only be changed in the config file").first).to_be_visible()
