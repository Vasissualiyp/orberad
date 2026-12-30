"""The boards beside the agents: machines, settings and the keyboard map."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from .conftest import App, post, toast

SECRET = {"type": "string", "title": "Token", "x-secret": True}


def test_a_machine_that_is_down_is_counted_and_leads_to_its_agents(app: App) -> None:
    with app.page() as (page, _):
        expect(page.locator('.rail [data-page="hosts"] .rail-count')).to_have_text("1")
        page.locator('.rail [data-page="hosts"]').click()
        expect(page.locator('.host-tile[data-host="box3"]')).to_have_attribute("data-state", "down")
        page.locator('.host-tile[data-host="box2"]').click()
        page.wait_for_url(re.compile(r"/app/agents$"))
        expect(page.get_by_role("combobox", name="Filter")).to_have_value('host:"box2"')
        refs = page.locator(".card").evaluate_all("n => n.map(e => e.dataset.ref)")
        assert refs and all(ref.startswith("box2/") for ref in refs), refs


def _with_secret(route) -> None:
    body = route.fetch().json()
    schema = next(s for s in body["schemas"] if s["owner"] == "fixture")
    schema["schema"]["properties"]["token"] = SECRET
    route.fulfill(body=json.dumps(body), content_type="application/json")


def test_settings_save_what_changed_and_reload_when_stale(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow("409")
        page.route("**/api/settings/schema", _with_secret)
        page.goto(f"{app.url}app/settings")
        part = page.locator('[data-owner="fixture"]')
        expect(page.locator('[data-owner="core"]')).to_be_visible()
        expect(part.get_by_label("Token")).to_have_value("")
        part.get_by_role("switch", name="verbose").click()
        with page.expect_request(
            lambda r: r.method == "POST" and r.url.endswith("/api/settings")
        ) as sent:
            part.get_by_role("button", name="Save").click()
        body = sent.value.post_data_json
        assert body["owner"] == "fixture" and body["values"] == {"verbose": True}, body
        assert isinstance(body["expect_rev"], int)
        expect(toast(page, "Saved")).to_be_visible()

        greeting = part.get_by_label("greeting")
        expect(part.get_by_role("switch", name="verbose")).to_be_checked()
        post(page, "/api/settings", {"owner": "fixture", "values": {"greeting": "moved"}})
        greeting.fill("mine")
        part.get_by_role("button", name="Save").click()
        expect(toast(page, "Changed elsewhere: reloaded")).to_be_visible()
        expect(greeting).to_have_value("moved")


def test_the_keyboard_map_lists_the_commands_without_a_conflict(app: App) -> None:
    with app.page() as (page, _):
        page.goto(f"{app.url}app/keys")
        keys = page.locator(".keymap")
        for label in ("New agent", "Go to Hosts", "Go to Settings", "Mark done"):
            expect(keys.get_by_role("cell", name=label, exact=True).first).to_be_visible()
        expect(page.locator(".keymap-clash")).to_have_count(0)
