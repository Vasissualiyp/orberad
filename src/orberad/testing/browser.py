"""Browser test helpers over Playwright: pages at the two sizes we design for, and a watch for
console errors, page errors and Content-Security-Policy violations."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from playwright.sync_api import Page, sync_playwright

DESKTOP: dict[str, Any] = {"viewport": {"width": 1280, "height": 800}}
PHONE: dict[str, Any] = {
    "viewport": {"width": 390, "height": 844},
    "is_mobile": True,
    "has_touch": True,
    "device_scale_factor": 3,
}
_CSP = "Content Security Policy"
_REPORT = """document.addEventListener('securitypolicyviolation', (event) => {
  console.error('Content Security Policy violation: ' + event.violatedDirective
    + ' ' + event.blockedURI);
});"""


@dataclass
class ConsoleWatch:
    errors: list[str] = field(default_factory=list)
    allowed: list[re.Pattern[str]] = field(default_factory=list)

    def allow(self, pattern: str) -> None:
        """Expect errors matching `pattern`, such as the browser's note about a refused request."""
        self.allowed.append(re.compile(pattern))

    def unexpected(self) -> list[str]:
        return [e for e in self.errors if not any(p.search(e) for p in self.allowed)]

    def _console(self, message: Any) -> None:
        if message.type == "error" or _CSP in message.text:
            self.errors.append(f"{message.text} [{message.location.get('url', '')}]")


def watch_console(page: Page) -> ConsoleWatch:
    """Call before the first navigation."""
    watch = ConsoleWatch()
    page.add_init_script(_REPORT)
    page.on("console", watch._console)
    page.on("pageerror", lambda error: watch.errors.append(f"page error: {error}"))
    return watch


def assert_clean(watch: ConsoleWatch) -> None:
    assert watch.unexpected() == [], "the page reported errors"


_SHARED: dict[str, Any] = {}  # the driver and the browsers launched while shared_browsers() lasts


@contextmanager
def shared_browsers() -> Iterator[None]:
    """While it lasts, browser_page launches each engine once and gives every page its own new
    context: a module of tests pays for one browser instead of one per test."""
    with sync_playwright() as driver:
        _SHARED["driver"] = driver
        try:
            yield
        finally:
            for name, launched in list(_SHARED.items()):
                if name != "driver":
                    launched.close()
            _SHARED.clear()


@contextmanager
def browser_page(
    engine: str = "chromium",
    viewport: dict[str, Any] = DESKTOP,
    color_scheme: str = "light",
    launch: dict[str, Any] | None = None,
    **context_options: Any,
) -> Iterator[Page]:
    """A page of a fresh browser and context. `viewport` is DESKTOP or PHONE; `launch` are the
    engine's launch arguments, such as `{"args": [...]}` for a made-up camera."""
    options = {**viewport, **context_options, "color_scheme": color_scheme}
    if engine == "firefox":
        options.pop("is_mobile", None)
    if "driver" in _SHARED:
        # other launch options need a browser of their own, shared by those who ask for the same
        key = f"{engine} {sorted(launch.items())}" if launch else engine
        if key not in _SHARED:
            _SHARED[key] = getattr(_SHARED["driver"], engine).launch(**(launch or {}))
        context = _SHARED[key].new_context(**options)
        try:
            context.set_default_timeout(10_000)
            yield context.new_page()
        finally:
            # A handler of page.route() may still be fetching: its error would come up in the next
            # call of the shared driver, which is another test's.
            for page in context.pages:
                page.unroute_all(behavior="ignoreErrors")
            context.close()
        return
    with sync_playwright() as driver:
        browser = getattr(driver, engine).launch(**(launch or {}))
        try:
            context = browser.new_context(**options)
            context.set_default_timeout(10_000)
            yield context.new_page()
        finally:
            browser.close()


def paired_page(server: Any, page: Page, link: str | None = None) -> Page:
    """Pair `page` through the server's pairing link and wait for the list of agents, which a wide
    screen shows only when the browser has chosen it over the graph."""
    page.add_init_script(
        "if (!localStorage.getItem('orberad.view'))"
        " localStorage.setItem('orberad.view', JSON.stringify('list'))"
    )
    page.goto(link or server.pair_link)
    page.wait_for_url(re.compile(r"/app/agents"))
    page.locator(".list").wait_for()
    return page
