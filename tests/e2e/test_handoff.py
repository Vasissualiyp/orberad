"""Handing off, duplicating and asking."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from agentctl_core.web.fixture import agent_refs

from .conftest import App, card, get, menu_item, post, sheet, toast

REFS = agent_refs()


def open_sheet(page, ref: str, label: str):
    card(page, ref).click(button="right")
    menu_item(page, label).click()
    return sheet(page)


def test_handing_off(app: App) -> None:
    with app.page() as (page, _):
        opened = open_sheet(page, REFS["unseen"], "Hand off…")
        expect(opened.locator(".brief")).to_contain_text("# Handoff from claude")
        with page.expect_response(re.compile(r"/handoff\?.*kind=opencode")):
            opened.get_by_role("radio", name="opencode").check()
        start = opened.get_by_role("button", name="Start")
        expect(start).to_be_enabled()
        with page.expect_request(lambda r: r.method == "POST" and "/handoff" in r.url) as sent:
            start.click()
        body = sent.value.post_data_json
        assert (body["kind"], body["via"], body["transcript"]) == ("opencode", "click", True)
        assert "expect_since" not in body
        toast(page, "Handed off to").get_by_role("button", name="Open").click()
        page.wait_for_url(lambda url: "/app/agents/" in url and REFS["unseen"] not in url)


def test_duplicating(app: App) -> None:
    with app.page() as (page, _):
        opened = open_sheet(page, REFS["unseen"], "Duplicate…")
        source = get(page, f"/api/agents/{REFS['unseen']}")["card"]
        expect(opened.get_by_label("Directory")).to_have_value(source["cwd"])
        opened.get_by_label("Prompt").fill("Try it again")
        with page.expect_request("**/duplicate") as sent:
            opened.get_by_label("Prompt").press("Enter")
        body = sent.value.post_data_json
        assert (body["prompt"], body["via"]) == ("Try it again", "key")
        page.wait_for_url(lambda url: "/app/agents/" in url and REFS["unseen"] not in url)


def test_asking(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"status of 409 .*/send")  # the stale send below
        ref = REFS["unseen"]
        since = get(page, f"/api/agents/{ref}")["card"]["state_since"]
        opened = open_sheet(page, ref, "Ask…")
        opened.get_by_role("button", name="Continue").click()
        post(page, f"/api/agents/{ref}/send", {"text": "someone else"})
        with page.expect_request("**/send") as sent:
            opened.get_by_role("button", name="Send", exact=True).click()
        assert sent.value.post_data_json == {"text": "Continue", "expect_since": since}
        expect(opened.get_by_text("The agent changed state")).to_be_visible()
        with page.expect_request("**/send") as again:
            opened.get_by_role("button", name="Send anyway").click()
        assert again.value.post_data_json == {"text": "Continue", "via": "click"}
        expect(toast(page, "Sent")).to_be_visible()
