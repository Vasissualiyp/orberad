"""The Plugins page in a browser, over the fixture server's made-up plugins in every state.

Screenshots of the states, the sheets and the add flow are saved under the test's tmp dir.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from agentctl_core.auth.identities import Identities
from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.password import PasswordProvider
from agentctl_core.auth.stepup import StepUp
from agentctl_core.kernel.clock import SystemClock
from agentctl_core.testing import browser
from agentctl_core.web.cmd import new_pairing

from .conftest import App, get, menu_item, post, sheet
from .test_a11y import _AUDIT, _CONTRAST
from .test_login import host_paths

WIDE = {"viewport": {"width": 1440, "height": 900}}
NARROW = {**browser.PHONE, "viewport": {"width": 360, "height": 780}}
SIZES = {"desktop": (WIDE, 32), "phone": (browser.PHONE, 44), "narrow": (NARROW, 44)}
TEXT = "h2, h3, p, li, strong, label, .btn, summary, .plugin-chip, .notice-line, .muted, a"
OVERFLOW = """() => {
  const wide = [document.documentElement, ...document.querySelectorAll('.sheet[open] *, main')];
  return wide.filter(e => e.scrollWidth - e.clientWidth > 1
    && getComputedStyle(e).overflowX !== 'visible').map(e => e.tagName + '.' + e.className);
}"""
LABELS = {
    "broken": ("failed", "Failed"),
    "cron": ("needs-sync", "Needs packages"),
    "extender": ("skipped", "Not loaded"),
    "lamps": ("pending", "Restart needed"),
    "needs": ("blocked", "Missing something"),
    "nixed": ("disabled", "Off"),
    "notes": ("ok", "On"),
    "forecast": ("ok", "On"),
    "twice": ("conflict", "Installed twice"),
}


# a link inside a sentence is as tall as its line; every control has to have room
CONTROLS = "button, a.btn, input:not([type=checkbox]), select, summary, label.check"


def pairing(app: App, role: str = "owner") -> str:
    """A further pairing link: the server's own is good once."""
    made = new_pairing(Pairing(host_paths(app)), app.url.rstrip("/"), name="", role=role)
    return made["link"]


def open_page(app: App, page) -> None:
    page.goto(app.url + "app/plugins")
    expect(page.locator("section[data-plugin='forecast']")).to_be_visible()


def row(page, ident: str):
    return page.locator(f"section[data-plugin='{ident}']")


def press(page, ident: str, name: str) -> None:
    row(page, ident).get_by_role("button", name=name, exact=True).click()


def state(page, ident: str, word: str) -> None:
    expect(row(page, ident)).to_have_attribute("data-state", word)


def jobs(page, **how) -> None:
    post(page, "/api/x/fixture/plugins-job", how)


def shot(page, shots: Path, name: str, smallest: int = 0) -> None:
    """A picture, and what every picture has to hold: nothing wider than the screen, readable."""
    page.evaluate("() => document.fonts.ready")
    # a sheet slides in: the picture waits for it
    page.wait_for_function(
        "() => document.getAnimations().every(a => a.playState === 'finished'"
        " || a.effect.getTiming().iterations === Infinity)"
    )
    expect(page.locator(".toast")).to_have_count(0)
    # the page scrolls inside itself: the window is made tall enough to hold all of it
    size = page.viewport_size
    tall = page.evaluate(
        "() => Math.max(...[...document.querySelectorAll('*')].filter(e => e.querySelector("
        "'.plugins') && getComputedStyle(e).overflowY !== 'visible')"
        ".map(e => e.scrollHeight - e.clientHeight), 0)"
    )
    if not page.locator("dialog[open], [role=menu]").count():
        page.set_viewport_size({"width": size["width"], "height": size["height"] + tall})
    page.screenshot(path=shots / f"{name}.png")
    assert page.evaluate(OVERFLOW) == []
    faint = [r for r in page.evaluate(_CONTRAST, TEXT) if r["text"] and r["ratio"] < 4.5]
    assert faint == []
    if smallest:
        found = page.evaluate(_AUDIT, CONTROLS)
        assert found and [e for e in found if not e["name"]] == []
        assert [e for e in found if min(e["w"], e["h"]) < smallest - 0.5] == []
    page.set_viewport_size(size)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("kind", SIZES)
def test_every_state_and_sheet_fits_and_can_be_read(
    app: App, tmp_path: Path, kind: str, theme: str
) -> None:
    size, smallest = SIZES[kind]
    with app.page(size=size, theme=theme) as (page, _):
        open_page(app, page)
        for ident, (word, label) in LABELS.items():
            state(page, ident, word)
            expect(row(page, ident).locator(".plugin-chip")).to_have_text(label)
        expect(page.locator(".plugins-banner")).to_contain_text("Restart to apply")
        press(page, "forecast", "Check for updates")
        expect(sheet(page).locator(".notice-line").first).to_be_visible()
        shot(page, tmp_path, "sheet-update")
        sheet(page).get_by_role("button", name="Cancel").click()

        page.get_by_role("button", name="Ask other machines").click()
        machines = page.locator(".plugin-machines")
        expect(machines).to_contain_text("forecast: 0.0.9 (here 0.1.0), On")
        expect(machines).to_contain_text("actl plugin push lamps box2")
        expect(machines).to_contain_text("box3 did not answer in 5 s")
        shot(page, tmp_path, "list", smallest)

        press(page, "broken", "Turn off")
        expect(sheet(page)).to_contain_text("extender needs it and will be turned off too.")
        shot(page, tmp_path, "sheet-turn-off")
        sheet(page).get_by_role("button", name="Cancel").click()

        row(page, "forecast").get_by_role("button", name="More for Forecast").click()
        shot(page, tmp_path, "menu")
        menu_item(page, "Remove").click()
        expect(sheet(page)).to_contain_text("Also delete its data")
        shot(page, tmp_path, "sheet-remove")
        sheet(page).get_by_role("button", name="Cancel").click()

        page.locator("[data-focus='page:add']").click()
        expect(sheet(page)).to_contain_text("Homebox")
        shot(page, tmp_path, "sheet-add")
        sheet(page).get_by_label("Git address").fill("https://example.com/actl-garden.git")
        sheet(page).get_by_role("button", name="Show plugin").click()
        expect(sheet(page).locator(".notice-line[data-warn]").first).to_be_visible()
        shot(page, tmp_path, "sheet-notice")


def test_settings_and_programs_are_told_once_where_they_are(app: App) -> None:
    with app.page() as (page, _):
        open_page(app, page)
        notes = row(page, "notes")
        assert notes.inner_text().count("rclone") == 1
        expect(notes).to_contain_text("Its settings are in config.toml, under [plugins.notes].")
        expect(row(page, "lamps")).not_to_contain_text("config.toml")
        row(page, "forecast").get_by_role("link", name="Settings").click()
        part = page.locator('.setting-part[data-owner="forecast"]')
        expect(part).to_be_in_viewport()
        expect(part.get_by_label("Place", exact=True)).to_be_visible()


def test_turning_off_takes_the_dependants_and_back(app: App) -> None:
    with app.page() as (page, _):
        open_page(app, page)
        press(page, "broken", "Turn off")
        sheet(page).get_by_role("button", name="Turn them all off").click()
        state(page, "broken", "disabled")
        state(page, "extender", "disabled")
        press(page, "extender", "Turn on")
        expect(sheet(page)).to_contain_text("It needs broken, which is turned off too.")
        sheet(page).get_by_role("button", name="Turn them all on").click()
        expect(row(page, "extender").locator(".plugin-chip")).not_to_have_text("Off")
        state(page, "broken", "failed")


def test_adding_shows_the_notice_installs_and_a_restart_applies_it(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"ERR_|Failed to load resource|NetworkError")
        open_page(app, page)
        page.locator("[data-focus='page:add']").click()
        sheet(page).get_by_label("Git address").fill("/tmp/somewhere")
        sheet(page).get_by_role("button", name="Show plugin").click()
        watch.allow(r"400")
        expect(sheet(page).get_by_role("alert")).to_contain_text("cannot be used")
        sheet(page).get_by_label("Git address").fill("https://example.com/actl-garden.git")
        sheet(page).get_by_role("button", name="Show plugin").click()
        notice = sheet(page).locator(".notice-line")
        expect(notice.first).to_have_text('Plugin garden "Garden" 0.1.0')
        # the warning is one sentence in one marked block
        expect(notice.last).to_contain_text("A plugin is code that runs as you")
        expect(notice.last).to_contain_text("Install only plugins whose authors you trust.")
        expect(notice.last).to_have_attribute("data-warn", "")
        sheet(page).get_by_role("button", name="Install").click()
        state(page, "garden", "pending")

        before = get(page, "/api/session")["epoch"]
        page.locator(".plugins-banner").get_by_role("button", name="Restart").click()
        state(page, "garden", "ok")
        state(page, "lamps", "ok")
        expect(page.locator(".plugins-banner")).to_have_count(0)
        assert get(page, "/api/session")["epoch"] != before


def test_a_missing_plugin_is_added_from_the_list(app: App) -> None:
    with app.page() as (page, _):
        open_page(app, page)
        press(page, "needs", "Add homebox")
        expect(sheet(page).locator(".notice-line").first).to_contain_text("homebox")
        sheet(page).get_by_role("button", name="Install").click()
        state(page, "homebox", "pending")
        state(page, "needs", "pending")


def test_packages_update_rollback_and_remove(app: App) -> None:
    with app.page() as (page, _):
        open_page(app, page)
        press(page, "cron", "Install its Python packages")
        state(page, "cron", "pending")

        press(page, "forecast", "Check for updates")
        sheet(page).get_by_role("button", name="Update").click()
        expect(row(page, "forecast").locator(".plugin-head")).to_contain_text("0.2.0")
        row(page, "forecast").get_by_role("button", name="More for Forecast").click()
        menu_item(page, "Go back to 0.1.0").click()
        sheet(page).get_by_role("button", name="Go back").click()
        expect(row(page, "forecast").locator(".plugin-head")).to_contain_text("0.1.0")

        row(page, "forecast").get_by_role("button", name="More for Forecast").click()
        menu_item(page, "Remove").click()
        sheet(page).get_by_label("Also delete its data").check()
        sheet(page).get_by_role("button", name="Remove").click()
        # the server still runs it, until a restart
        state(page, "forecast", "pending")
        expect(row(page, "forecast")).to_contain_text("Removed. Restart to finish.")


def test_safe_mode_is_said_on_top(app: App, tmp_path: Path) -> None:
    for size, theme in ((WIDE, "light"), (NARROW, "dark")):
        with app.page(size=size, theme=theme, link=pairing(app)) as (page, _):
            post(page, "/api/x/fixture/plugins-safe", {"safe": True})
            open_page(app, page)
            banner = page.locator(".plugins-banner[data-safe]")
            expect(banner).to_have_attribute("role", "alert")
            expect(banner).to_contain_text("Safe mode: no plugin is loaded. The last start")
            state(page, "forecast", "safe")
            shot(page, tmp_path, f"safe-{theme}")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_viewer_only_looks(app: App, tmp_path: Path, theme: str) -> None:
    link = pairing(app, "viewer")
    with app.page(size=browser.PHONE, theme=theme, link=link) as (page, _):
        open_page(app, page)
        shot(page, tmp_path, f"viewer-{theme}")
        body = page.locator(".plugins")
        expect(body.locator("button")).to_have_count(0)
        expect(body.locator(".plugin-source")).to_have_count(0)
        assert "example.com" not in body.inner_text()
        expect(page.locator(".plugins-banner")).to_contain_text("A restart is needed")
        expect(row(page, "needs").locator(".plugin-step")).not_to_contain_text("Add plugin")


def test_a_job_is_followed_after_a_reload(app: App, tmp_path: Path) -> None:
    with app.page() as (page, _):
        open_page(app, page)
        jobs(page, seconds=4)
        press(page, "cron", "Install its Python packages")
        progress = page.locator(".plugins-progress")
        expect(progress).to_have_text("Installing Python packages…")
        page.reload()
        expect(progress).to_have_text("Installing Python packages…")
        shot(page, tmp_path, "running")
        state(page, "cron", "pending")
        expect(progress).to_have_text("")


def test_a_failed_job_says_why(app: App, tmp_path: Path) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        open_page(app, page)
        jobs(page, seconds=0.1, fail="trial_failed")
        press(page, "cron", "Install its Python packages")
        failure = page.locator(".plugins-top [role='alert']")
        expect(failure).to_contain_text("demo did not start: ValueError: made to fail.")
        state(page, "cron", "needs-sync")
        shot(page, tmp_path, "failed-job")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_step_up_is_asked_for_and_the_change_goes_on(app: App, tmp_path: Path, theme) -> None:
    with app.page(size=browser.PHONE, theme=theme) as (page, watch):
        watch.allow(r"403")
        open_page(app, page)
        paths = host_paths(app)
        PasswordProvider(paths, SystemClock()).set_password("a long enough password", totp="off")
        Identities(paths).add("password", "owner")
        StepUp(paths).forget(get(page, "/api/session")["device"]["id"])
        # a directory named in the config may have changed: turning it on needs a fresh proof
        press(page, "nixed", "Turn on")
        asks = page.locator("dialog").filter(has_text="Confirm it is you")
        expect(asks).to_be_visible()
        shot(page, tmp_path, f"step-up-{theme}")
        asks.locator("#confirm-password").fill("a long enough password")
        asks.get_by_role("button", name=re.compile("^Confirm")).first.click()
        state(page, "nixed", "pending")
