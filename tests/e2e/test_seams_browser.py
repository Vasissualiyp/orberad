"""The sample extension in a real browser, at desktop and phone size, over the fixture server."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect

from agentctl_core.testing import browser, web

from .conftest import by_rank

TESTS = Path(__file__).resolve().parent.parent
ENTRIES = "sample_ext.a:CONTRIBUTOR,sample_ext.b:CONTRIBUTOR"
SIZES = ("desktop", "phone")


@contextmanager
def paired(size: str, contrib: str) -> Iterator[Any]:
    """A paired page on a fixture server of its own; the console must stay clean."""
    path = os.pathsep.join(filter(None, [str(TESTS), os.environ.get("PYTHONPATH")]))
    env = {"PYTHONPATH": path, "ACTL_CONTRIB": contrib}
    viewport = browser.PHONE if size == "phone" else browser.DESKTOP
    with (
        web.ServerProcess("--fixture", "--seed", "0", "--clock", "manual", env=env) as server,
        browser.browser_page("chromium", viewport) as page,
    ):
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        if size == "phone":
            by_rank(page)
        yield page
        browser.assert_clean(watch)


def open_navigation(page: Any, size: str) -> Any:
    """Where the pages are listed: the rail, or the More sheet of a phone."""
    if size == "desktop":
        return page.locator(".rail")
    page.locator(".ribbon").get_by_role("button", name="More").click()
    return page.locator(".more-pages")


@pytest.mark.parametrize("size", SIZES)
def test_the_badge_and_the_page_of_the_extension(size: str) -> None:
    with paired(size, ENTRIES) as page:
        badge = page.locator(".card .badge").filter(has_text="B")
        expect(badge.first).to_be_visible()
        entry = open_navigation(page, size).get_by_text("Sample", exact=True)
        if size == "desktop":  # the rail shows icons; the title is the link's name
            entry = page.locator('.rail [data-page="sample-a"]')
        entry.click()
        page.wait_for_url(re.compile(r"/app/x/sample-a"))
        greeting = page.get_by_test_id("sample-greeting")
        expect(greeting).to_contain_text("hello from b")
        expect(greeting).to_contain_text("alice")


@pytest.mark.parametrize("size", SIZES)
def test_without_the_extension_neither_appears(size: str) -> None:
    with paired(size, "") as page:
        expect(page.locator(".card").first).to_be_visible()
        expect(page.locator(".card .badge").filter(has_text="B")).to_have_count(0)
        navigation = open_navigation(page, size)
        expect(navigation).to_be_visible()
        expect(navigation.get_by_text("Sample", exact=True)).to_have_count(0)
        expect(page.locator('[data-page="sample-a"]')).to_have_count(0)


def test_browser_features_follow_the_bundles_of_the_page() -> None:
    allowed = "f => document.featurePolicy.allowsFeature(f)"
    with paired("desktop", ENTRIES) as page:
        assert page.evaluate(allowed, "microphone") is True  # sample-a's bundle asks for it
        assert page.evaluate(allowed, "camera") is False
    with paired("desktop", "") as page:
        assert page.evaluate(allowed, "microphone") is False


def test_an_inline_image_is_shown_under_the_document_policy() -> None:
    with paired("desktop", ENTRIES) as page:
        address = page.url.split("/app/", 1)[0] + "/api/x/sample-a/pixel.png"
        answer = page.goto(address)
        assert answer is not None and answer.status == 200
        assert answer.headers["content-disposition"] == "inline"
        assert answer.headers["content-security-policy"].startswith(
            "default-src 'none'; object-src"
        )
        width = page.evaluate("() => document.images[0] && document.images[0].naturalWidth")
        assert width == 1
