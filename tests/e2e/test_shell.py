"""The frame around the pages: rail, palette, help, pane focus, toasts and About."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from agentctl_core.web.fixture import agent_refs

from .conftest import App, card, get, open_agent, toast, wait_idle

# a command as a plugin would contribute it, slipped in among the built-in ones
_PLUGIN_COMMAND = """export function register(points) {
  points.contribute('core.commands', {
    id: 'sample.hello', label: 'Say hello', keys: ['g h'], scope: 'global',
    group: 'Other', run: () => {},
  });"""

_MARK = """async ([ref, state]) => {
  const main = document.querySelector('script[type=module]').src;
  const at = path => new URL(path, main).href;
  const agent = await import(at('../actions/agent.js'));
  const { sdkFor } = await import(at('../sdk/index.js'));
  await agent.mark(sdkFor('core'), ref, state);
}"""


def with_command(route) -> None:
    answer = route.fetch()
    body = answer.text().replace("export function register(points) {", _PLUGIN_COMMAND)
    route.fulfill(response=answer, body=body)


def card_of(page, ref: str) -> dict:
    return next(c for c in get(page, "/api/fleet")["cards"] if c["ref"] == ref)


def test_the_rail_palette_and_help(app: App) -> None:
    with app.page() as (page, _):
        page.route("**/builtins/shell.js*", with_command)
        page.reload()
        page.locator(".card").first.wait_for()
        rail = page.locator(".rail")
        expect(rail.locator('[data-page="agents"]')).to_have_attribute("aria-current", "page")
        expect(rail.locator('[data-page="inbox"] .rail-count')).to_have_text(re.compile(r"^\d+$"))
        page.keyboard.press(":")
        box = page.get_by_role("combobox", name="Command")
        box.press_sequentially("inb")
        page.keyboard.press("Tab")
        expect(box).to_have_value("inbox")
        page.keyboard.press("Enter")
        page.wait_for_url(re.compile(r"/app/inbox$"))
        expect(page.locator("dialog")).to_have_count(0)
        page.keyboard.press(":")
        box.press_sequentially("theme dark")
        page.keyboard.press("Enter")
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        page.keyboard.press(":")
        expect(box).to_be_focused()
        page.keyboard.press("ArrowUp")
        expect(box).to_have_value("theme dark")
        page.keyboard.press("Escape")
        page.keyboard.press(":")
        box.press_sequentially("nonsense")
        page.keyboard.press("Enter")
        expect(toast(page, "No command nonsense")).to_be_visible()

        page.keyboard.press("g")
        expect(page.locator(".keyhint")).to_have_text("g")
        page.keyboard.press("f")
        page.wait_for_url(re.compile(r"/app/agents$"))
        page.keyboard.press("?")
        sheet = page.get_by_role("dialog", name="Keyboard")
        expect(sheet).to_be_visible()
        keys = sheet.locator(".keys kbd").all_text_contents()
        for key in ("?", ":", "g f", "g a", "g i", "g h", "H", "L", "\\", "m"):
            assert key in keys, key
        expect(sheet).to_contain_text("Say hello")
        page.keyboard.press("g")  # keys are inert under an overlay
        page.keyboard.press("i")
        expect(sheet).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("dialog")).to_have_count(0)


def dimmed(page, scope: str) -> float:
    pane = page.locator(f".pane-{scope}")
    return float(pane.evaluate("e => getComputedStyle(e).opacity"))


def test_pane_focus_and_the_folded_column(app: App) -> None:
    with app.page() as (page, _):
        page.emulate_media(reduced_motion="reduce")
        open_agent(page, agent_refs()["stream"])
        page.locator(".turn").first.wait_for()
        page.locator(".chat-title").click()
        page.keyboard.press("H")
        expect(page.locator("body")).to_have_attribute("data-kfocus", "key")
        expect(page.locator(".pane-list")).to_have_attribute("data-focus", "")
        assert dimmed(page, "chat") < 0.9
        page.keyboard.press("L")
        expect(page.locator(".pane-chat")).to_have_attribute("data-focus", "")
        assert dimmed(page, "list") < 0.9
        duration = page.locator(".pane-list").evaluate(
            "e => getComputedStyle(e).transitionDuration"
        )
        assert duration == "0s"
        page.locator(".chat-title").click()
        expect(page.locator("body")).to_have_attribute("data-kfocus", "mouse")
        assert dimmed(page, "list") > 0.9

        page.keyboard.press("\\")
        expect(page.locator(".pane-list")).to_be_hidden()
        page.reload()
        expect(page.get_by_role("button", name="Show the column")).to_be_visible()
        expect(page.locator(".pane-list")).to_be_hidden()
        page.get_by_role("button", name="Show the column").click()
        expect(page.locator(".pane-list")).to_be_visible()


def test_a_toast_offers_to_undo(app: App) -> None:
    with app.page() as (page, _):
        ref = agent_refs()["stream"]
        card(page, ref).wait_for()
        before = card_of(page, ref).get("mark")
        page.evaluate(_MARK, [ref, "done"])
        note = toast(page, "Marked done")
        expect(note).to_be_visible()
        assert card_of(page, ref)["mark"] == "done"
        note.get_by_role("button", name="Undo").click()
        expect(note).to_have_count(0)
        wait_idle(page)
        assert card_of(page, ref).get("mark") == before
        page.evaluate(_MARK, [ref, "idle"])
        page.locator("body").click(position={"x": 700, "y": 5})
        page.keyboard.press(":")
        expect(page.get_by_role("combobox", name="Command")).to_be_focused()
        page.keyboard.type("undo")
        page.keyboard.press("Enter")
        wait_idle(page)
        assert card_of(page, ref).get("mark") == before


def test_about_names_the_licence_and_switches_the_theme(app: App) -> None:
    with app.page() as (page, _):
        page.get_by_role("button", name="About").click()
        dialog = page.get_by_role("dialog", name="About")
        expect(dialog).to_contain_text("GNU AGPL v3 or later")
        expect(dialog.get_by_role("link", name="Licence")).to_have_attribute(
            "href", "/about/licence"
        )
        expect(dialog.get_by_role("link", name="Source code")).to_be_visible()
        expect(dialog).to_contain_text("(owner)")
        dialog.get_by_role("radio", name="Dark").check()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        page.reload()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        page.get_by_role("button", name="About").click()
        page.get_by_role("button", name="Sign out").click()
        page.wait_for_url(re.compile(r"/login$"))
