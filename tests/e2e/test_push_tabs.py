"""Notifications with more than one tab, as an installed app and around the page's start: without
push one tab shows the browser's notification and none while another is looked at; an installed
app offers no install; a note right after the page opens is not lost; a reply that a sign-in page
gets in its address is taken out of it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from .conftest import App, _served, post, step, toast
from .test_push import ENV, focused, show, until

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module

# what the browser would have shown, in storage that the tabs share
SHOWN = """(() => {
  Object.defineProperty(Notification, 'permission', {get: () => 'granted', configurable: true});
  ServiceWorkerRegistration.prototype.showNotification = async (title) => {
    const list = JSON.parse(localStorage.getItem('t.shown') || '[]');
    localStorage.setItem('t.shown', JSON.stringify([...list, title]));
  };
  if (localStorage.getItem('t.installed')) {
    const real = window.matchMedia.bind(window);
    window.matchMedia = (query) =>
      query === '(display-mode: standalone)' ? {matches: true} : real(query);
  }
})();"""

_FRAMES = """(() => {
  const Real = window.EventSource;
  window.__notes = 0;
  window.EventSource = class extends Real {
    constructor(...args) {
      super(...args);
      this.addEventListener('notify', (e) => {
        if (e.data.includes('Test notification')) window.__notes += 1;
      });
    }
  };
})();"""

_OFFER = """() => { const event = new Event('beforeinstallprompt', {cancelable: true});
  event.prompt = async () => ({outcome: 'accepted'});
  window.dispatchEvent(event); }"""


@pytest.fixture
def served(tmp_path: Path) -> Iterator[App]:
    with _served({"ORBERAD_HOME": str(tmp_path / "orberad"), **ENV}) as app:
        yield app


def _shown(page: Any) -> list[str]:
    return page.evaluate("JSON.parse(localStorage.getItem('t.shown') || '[]')")


def _listening(page: Any, url: str) -> None:
    """A tab whose notification client has started and is not looked at."""
    with page.expect_response(lambda r: r.url.endswith("/api/notify/presence")):
        page.goto(url)
    focused(page, False)


def test_one_tab_shows_the_note_and_none_while_another_is_looked_at(served: App) -> None:
    with served.page(pair=False) as (first, _):
        first.context.add_init_script(SHOWN)
        first.goto(served.server.pair_link)
        first.wait_for_url("**/app/agents")
        _listening(first, f"{served.url}app/agents")
        second = first.context.new_page()
        _listening(second, f"{served.url}app/settings")

        step(first, seconds=13)  # an agent asks for permission
        first.wait_for_function("() => localStorage.getItem('t.shown') !== null")
        second.wait_for_timeout(1000)
        heard = _shown(first)  # both tabs heard each note; each was shown once
        assert len(heard) == len(set(heard)), heard

        focused(second, True)
        step(first, seconds=17)  # it finishes
        expect(toast(second, "finished")).to_be_visible()
        first.wait_for_timeout(1000)
        assert _shown(first) == heard


def test_an_installed_app_offers_no_install(served: App) -> None:
    with served.page() as (page, _):
        page.add_init_script(SHOWN)
        row = page.locator(".notify-part", has_text="Install as app")
        show(page, served)
        page.evaluate(_OFFER)
        expect(row).to_be_visible()
        page.evaluate("localStorage.setItem('t.installed', '1')")
        show(page, served)
        page.evaluate(_OFFER)
        expect(page.locator(".notify-state")).to_be_visible()
        expect(row).to_be_hidden()


def test_a_note_before_the_client_has_started_gets_its_toast(served: App) -> None:
    with served.page() as (page, _):
        # the frames of notes, as they come; the client's code is held back until let go
        page.add_init_script(_FRAMES)
        held: list[Any] = []

        def hold(route: Any) -> None:  # a bound method is no handler to playwright
            held.append(route)

        page.route("**/notify/client.js", hold)
        page.goto(f"{served.url}app/agents")
        expect(page.locator(".card").first).to_be_visible()
        post(page, "/api/notify/test", {})
        page.wait_for_function("() => window.__notes > 0")
        until(lambda: held)
        held[0].continue_()
        expect(toast(page, "Test notification")).to_be_visible()


def test_a_burst_of_notes_takes_two_toasts_and_leaves_an_undo(served: App) -> None:
    with served.page() as (page, _):
        page.add_init_script(_FRAMES)
        with page.expect_response(lambda r: r.url.endswith("/api/notify/presence")):
            page.goto(f"{served.url}app/agents")
        expect(page.locator(".card").first).to_be_visible()
        # what a person's own act answers, as marking an agent done does
        page.evaluate(
            """async () => {
              const main = document.querySelector('script[type=module][src*="shell/main.js"]');
              const { ui } = await import(main.src.replace('shell/main.js', 'sdk/index.js'));
              ui.toast('Marked done', { action: { label: 'Undo', run() {} } });
            }"""
        )
        for _ in range(3):
            post(page, "/api/notify/test", {})
        page.wait_for_function("() => window.__notes >= 3")
        expect(toast(page, "Test notification")).to_have_count(2)
        expect(toast(page, "Marked done")).to_be_visible()


def test_a_reply_is_taken_out_of_the_address_of_the_sign_in_page(served: App) -> None:
    with served.page(pair=False) as (page, _):
        # a notification opened the app in a browser whose session has ended
        page.goto(f"{served.url}app/agents/box1/claude-fx02#reply=private%20words")
        page.wait_for_url("**/login**")
        page.wait_for_function("() => location.hash === ''")
        assert "private" not in page.evaluate("location.href")
