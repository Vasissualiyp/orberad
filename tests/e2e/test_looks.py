"""A look chosen in the browser: its sheets, its sizes, and the ways out of it."""

from __future__ import annotations

import re
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect

from orberad.testing import browser

from .test_seams_browser import paired

LOOK = "sample_ext.e:CONTRIBUTOR"
_VARS = """() => ['look', 'more', 'scheme'].map((name) => getComputedStyle(document.documentElement)
  .getPropertyValue(`--sample-${name}`).trim())"""
_FETCHED = """() => performance.getEntriesByType('resource')
  .map((e) => e.name).filter((n) => n.includes('/x/sample-e/') && n.endsWith('.css'))
  .map((n) => n.split('/').pop())"""


def choose(page: Any, group: str, name: str) -> None:
    """A press on a segment; a change of design loads the page again."""
    page.get_by_role("radiogroup", name=group).get_by_role("radio", name=name).click()


_FIRST_PAINT = (
    """() => performance.getEntriesByName('first-contentful-paint')[0]?.startTime ?? null"""
)


@pytest.mark.parametrize("slow", ["look.css", "dark.css"])
def test_the_page_is_not_painted_before_a_slow_file_of_its_look(slow: str) -> None:
    with paired("desktop", LOOK) as page:
        page.evaluate(
            "() => { localStorage.setItem('orberad.look', 'sample-e');"
            " localStorage.setItem('orberad.theme', 'dark'); }"
        )
        cdp = page.context.new_cdp_session(page)
        held: list[str] = []
        cdp.on("Fetch.requestPaused", lambda event: held.append(event["requestId"]))
        cdp.send("Fetch.enable", {"patterns": [{"urlPattern": f"*/x/sample-e/{slow}*"}]})
        page.reload(wait_until="commit")
        # no animation frame comes while the paint is held: polled by time
        page.wait_for_function(
            "() => document.querySelector('#app')?.children.length > 0", polling=100
        )
        page.wait_for_timeout(800)  # the page would have been painted long before
        assert page.evaluate(_FIRST_PAINT) is None
        assert len(held) == 1
        cdp.send("Fetch.continueRequest", {"requestId": held[0]})
        page.wait_for_function("() => performance.getEntriesByName('first-contentful-paint')[0]")
        assert page.evaluate(_VARS) == ["on", "on", "dark"]


def test_a_look_is_fetched_and_applied_only_when_chosen() -> None:
    with paired("desktop", LOOK) as page:
        html = page.locator("html")
        expect(html).to_have_attribute("data-look", "base")
        assert page.evaluate(_VARS) == ["", "", ""]
        assert page.evaluate(_FETCHED) == []

        page.get_by_role("button", name="About").click()
        choose(page, "Design", "Sample look")
        expect(html).to_have_attribute("data-look", "sample-e")
        page.locator(".list .card").first.wait_for()
        page.wait_for_function(
            "() => getComputedStyle(document.documentElement).getPropertyValue('--sample-scheme')"
        )
        assert page.evaluate(_VARS) == ["on", "on", "light"]

        # brightness stays live: the look's files follow it without a reload
        page.evaluate("() => (window.__same = true)")
        page.get_by_role("button", name="About").click()
        choose(page, "Theme", "Dark")
        page.wait_for_function(
            "() => getComputedStyle(document.documentElement)"
            ".getPropertyValue('--sample-scheme').trim() === 'dark'"
        )
        assert page.evaluate("() => window.__same") is True
        page.keyboard.press("Escape")

        # the graph draws with the look's sizes, within their ranges
        page.locator(".view-graph").click()
        core = page.locator(".graph-svg .nd:not(.sub) .core").first
        expect(core).to_have_attribute("r", "22")
        expect(page.locator(".graph-svg .nd .name").first).to_have_text(re.compile(r"^.{1,8}$"))

        # `?look=base` leaves a broken design once, and keeps the choice
        address = page.url
        page.goto(address + "?look=base")
        expect(html).to_have_attribute("data-look", "base")
        assert page.evaluate("() => localStorage.getItem('orberad.look')") == "sample-e"
        page.goto(address)
        expect(html).to_have_attribute("data-look", "sample-e")

        # one that is not installed any more is forgotten
        page.evaluate("() => localStorage.setItem('orberad.look', 'gone')")
        page.reload()
        expect(html).to_have_attribute("data-look", "base")
        assert page.evaluate("() => localStorage.getItem('orberad.look')") is None


def test_a_phone_chooses_the_design_in_its_more_sheet() -> None:
    with paired("phone", LOOK) as page:
        page.locator(".ribbon").get_by_role("button", name="More").click()
        choose(page, "Design", "Sample look")
        expect(page.locator("html")).to_have_attribute("data-look", "sample-e")
        assert page.viewport_size == browser.PHONE["viewport"]


def test_without_a_look_nothing_offers_one() -> None:
    with paired("desktop", "") as page:
        page.get_by_role("button", name="About").click()
        expect(page.get_by_role("radiogroup", name="Theme")).to_be_visible()
        expect(page.get_by_role("radiogroup", name="Design")).to_have_count(0)
