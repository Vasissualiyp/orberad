"""The three browser engines start under the test isolation (run with scripts/check e2e)."""

from __future__ import annotations

import pytest

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.mark.parametrize("engine", ["chromium", "firefox", "webkit"])
def test_browser_starts(engine: str) -> None:
    with sync_api.sync_playwright() as p:
        browser = getattr(p, engine).launch()
        try:
            page = browser.new_page()
            page.set_content("<p id='x'>ok</p>")
            assert page.text_content("#x") == "ok"
        finally:
            browser.close()


def test_launch_options_reach_a_browser_of_their_own() -> None:
    from orberad.testing import browser

    fake = {"args": ["--use-fake-device-for-media-stream", "--user-agent=orberad-test"]}
    agent = "() => navigator.userAgent"
    with browser.shared_browsers():
        with browser.browser_page() as page:
            assert page.evaluate(agent) != "orberad-test"
        with browser.browser_page(launch=fake) as page:
            assert page.evaluate(agent) == "orberad-test"
        with browser.browser_page() as page:
            assert page.evaluate(agent) != "orberad-test"
    with browser.browser_page(launch=fake) as page:
        assert page.evaluate(agent) == "orberad-test"
