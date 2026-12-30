"""The filter of a list: its language, completion, the search of conversations and its help."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from agentctl_core.web.fixture import agent_refs

from .conftest import App, sheet


def test_filter_completion_search_and_help(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, _):
        page.goto(app.url + "app/inbox")
        rows = page.locator(".row")
        box = page.locator(".inbox .filter input")
        rows.first.wait_for()
        everything = rows.count()

        box.fill("host:box2 -state:dead")
        expect(rows).to_have_count(3)
        box.fill('group:"docs"')
        expect(rows).to_have_count(1)
        page.get_by_role("button", name="Clear the filter").click()
        expect(rows).to_have_count(everything)

        # two letters offer the field, none active; Tab takes it and its values follow
        box.press_sequentially("ho")
        options = page.get_by_role("option")
        expect(options).to_have_text(["host:"])
        assert box.get_attribute("aria-activedescendant") is None
        box.press("Tab")
        expect(box).to_have_value("host:")
        expect(options.first).to_have_attribute("aria-selected", "true")
        box.press("ArrowDown")
        box.press("Enter")
        expect(box).to_have_value("host:box2 ")
        expect(rows).to_have_count(3)
        box.press_sequentially("st")
        expect(options).to_have_count(1)
        box.press("Escape")
        expect(options).to_have_count(0)
        expect(box).to_be_focused()

        # a word that only a conversation holds
        box.fill("halfway")
        expect(page.locator(".filter-hint")).to_contain_text("+1 from conversations")
        expect(rows).to_have_count(1)
        expect(rows).to_have_attribute("data-ref", refs["limit"])

        # it is kept for the page
        page.reload()
        expect(box).to_have_value("halfway")
        expect(rows).to_have_count(1)

        # the list shows the hit, and opens the chat at the turn it was found in
        page.goto(app.url + "app/agents")
        page.locator(".list .filter input").fill("halfway")
        card = page.locator(f'.card[data-ref="{refs["limit"]}"]')
        expect(card.locator(".badge")).to_have_text("1")
        expect(card.locator(".card-attention")).to_have_text("Halfway through.")
        with page.expect_request(re.compile(r"/transcript\?.*around=t0003")):
            card.click()
        expect(page).to_have_url(re.compile(r"\?turn=t0003$"))
        hit = page.locator('.turn[data-turn="t0003"]')
        expect(hit).to_have_class(re.compile(r"\bturn-hit\b"))
        expect(hit).to_be_in_viewport()
        expect(hit).not_to_have_class(re.compile(r"\bturn-hit\b"), timeout=4000)
        page.reload()  # the address keeps the turn
        expect(hit).to_have_class(re.compile(r"\bturn-hit\b"))

        page.get_by_role("button", name="How to filter").click()
        expect(sheet(page)).to_contain_text("group:none")
