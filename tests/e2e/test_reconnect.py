"""The event stream breaks: nothing is lost, doubled or forgotten."""

from __future__ import annotations

from playwright.sync_api import expect

from agentctl_core.web.fixture import agent_refs

from .conftest import SERVE, App, get, open_agent, post, retry, step, turn_ids

SIGNED_OUT = "This browser was signed out"


def drop(page) -> None:
    assert post(page, "/api/x/fixture/streams/drop", {})["dropped"] >= 1


def snapshot(page) -> tuple[list[str], list[str]]:
    cards = page.locator(".card").evaluate_all("n => n.map(e => e.dataset.ref)")
    return cards, turn_ids(page)


def live(page) -> None:
    expect(page.locator(".conn")).to_be_hidden()


def watching(app: App, page, ref: str) -> None:
    open_agent(page, ref)
    page.locator(".turn").first.wait_for()
    live(page)


def test_reconnect_no_lost_or_doubled_turns(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"(?i)events|ERR_INCOMPLETE|connection|interrupted|Failed to load")
        ref = agent_refs()["marked"]
        watching(app, page, ref)
        box = page.locator("[data-composer]")
        box.fill("before the drop")
        box.press("Enter")
        drop(page)
        expect(page.locator(".conn")).to_be_visible()
        expect(page.locator(".conn")).to_contain_text("Offline")
        step(page, seconds=10)
        retry(page)
        live(page)
        expect(page.locator(".turn.assistant").last).to_contain_text("reply: before the drop")
        ids = turn_ids(page)
        assert len(ids) == len(set(ids))
        expect(page.locator(".turn.user").filter(has_text="before the drop")).to_have_count(1)


def test_a_missed_ring_is_refilled_like_a_fresh_load(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"(?i)events|ERR_INCOMPLETE|connection|interrupted|Failed to load")
        ref = agent_refs()["stream"]
        watching(app, page, ref)
        drop(page)
        expect(page.locator(".conn")).to_contain_text("Offline")
        step(page, steps=700)
        retry(page)
        live(page)
        step(page, seconds=1)
        page.wait_for_load_state()
        held = snapshot(page)
        page.reload()
        page.locator(".turn").first.wait_for()
        live(page)
        expect(page.locator(".card")).to_have_count(len(held[0]))
        page.wait_for_function(
            "n => document.querySelectorAll('.turns > [data-turn]').length === n",
            arg=len(held[1]),
        )
        assert snapshot(page) == held


def test_a_server_restart_keeps_what_was_typed(app: App) -> None:
    from agentctl_core.testing import web

    with app.page() as (page, watch):
        watch.allow(r"(?i)events|ERR_|connection|interrupted|Failed to load|NetworkError")
        ref = agent_refs()["marked"]
        watching(app, page, ref)
        page.locator("[data-composer]").fill("half a thought")
        port = app.server.port
        app.server.stop()
        expect(page.locator(".conn")).to_contain_text("Offline")
        # retry() below presses by script: here, with no server to come back to, a person can too
        button = page.get_by_role("button", name="Retry now")
        expect(button).to_be_visible()
        button.click(trial=True)
        app.server = web.ServerProcess(*SERVE, env=app.env, port=port)
        retry(page)
        live(page)
        expect(page.locator("[data-composer]")).to_have_value("half a thought")
        assert page.url.endswith(ref)
        expect(page.locator(".turn").first).to_be_visible()


def test_a_revoked_device_is_signed_out_and_stops_trying(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"(?i)401|events|connection|Failed to load")
        live(page)
        device = next(d for d in _devices(page) if d["current"])
        requests = []
        page.on("request", lambda r: requests.append(r.url) if "/api/events" in r.url else None)
        post(page, f"/api/devices/{device['id']}/revoke", {"confirm_self": True})
        expect(page.locator(".signed-out")).to_contain_text(SIGNED_OUT)
        expect(page.get_by_role("link", name="Sign in")).to_have_attribute("href", "/login")
        seen = len(requests)
        page.wait_for_timeout(1500)  # longer than the first pause: there must be no retry
        assert len(requests) == seen


def _devices(page) -> list[dict]:
    return get(page, "/api/devices")["devices"]
