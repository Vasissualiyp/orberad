"""The inbox: its rows, answering in place, the bulk answer and what never moves."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from agentctl_core.testing import browser
from agentctl_core.web.fixture import agent_refs

from .conftest import App, fault, get, sheet, step, toast, wait_idle


def inbox(app: App, page: Any) -> None:
    page.goto(app.url + "app/inbox")
    page.locator(".row").first.wait_for()


def row(page: Any, ref: str) -> Any:
    return page.locator(f'.row[data-ref="{ref}"]')


def posted(page: Any, action: str) -> list[dict[str, Any]]:
    """The bodies posted to one action from now on."""
    bodies: list[dict[str, Any]] = []
    page.on(
        "request",
        lambda r: (
            bodies.append(r.post_data_json)
            if r.method == "POST" and r.url.endswith(f"/{action}")
            else None
        ),
    )
    return bodies


def test_sections_and_answers_in_place(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, watch):
        watch.allow(r"status of 409 .*/answer")  # the stale answer below
        inbox(app, page)
        expect(page.locator(".inbox-section h2")).to_have_text(["Needs you", "Limited", "Finished"])
        answers = posted(page, "answer")

        permission = row(page, refs["permission"])
        second = permission.get_by_role("button", name="2 · Yes, and don't ask again")
        second.click()
        expect(sheet(page)).to_contain_text("Run `pytest -q` in demo-project?")
        expect(sheet(page)).to_contain_text("2 · Yes, and don't ask again")
        expect(sheet(page).get_by_role("button", name="Cancel")).to_be_focused()
        fault(page, "act", "stale", 1)
        sheet(page).get_by_role("button", name="Confirm").click()
        expect(toast(page, "moved on")).to_be_visible()
        second.click()
        sheet(page).get_by_role("button", name="Confirm").click()
        expect(permission).to_have_count(0)
        assert answers[-1]["choice"] == "2" and answers[-1]["confirm"] is True
        assert answers[-1]["label"] == "Yes, and don't ask again"

        row(page, refs["question"]).get_by_role("button", name="2 · CSV").click()
        expect(row(page, refs["question"])).to_have_count(0)
        assert answers[-1]["parts"] == [{"key": "q0", "values": ["CSV"]}]

        multi = row(page, refs["multiselect"])
        multi.get_by_label("1 · lint").check()
        multi.get_by_label("3 · tests").check()
        expect(multi).to_contain_text("choose 1–3 · 2 selected")
        multi.get_by_role("button", name="Send answer").click()
        expect(multi).to_have_count(0)
        assert answers[-1]["parts"] == [{"key": "q0", "values": ["lint", "tests"]}]

        form = row(page, refs["form"])
        send = form.get_by_role("button", name="Send answer")
        expect(send).to_be_disabled()
        form.get_by_label("2 · beta").check()
        expect(send).to_be_disabled()
        form.get_by_label("Your answer").first.fill("spring")
        form.get_by_label("Your answer").last.fill("3")
        send.click()
        expect(form).to_have_count(0)
        assert [p["key"] for p in answers[-1]["parts"]] == ["q0", "q1", "q2"]


def test_bulk_text_focus_pin_and_an_empty_filter(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, _):
        inbox(app, page)
        answers, sends = posted(page, "answer"), posted(page, "send")

        page.get_by_role("button", name="Select", exact=True).click()
        for name in ("permission", "question", "unseen"):
            row(page, refs[name]).get_by_role("checkbox").check()
        expect(page.locator(".bulk-count")).to_have_text("3 selected")
        page.get_by_role("button", name="Answer or message…").click()
        sheet(page).get_by_role("textbox").fill("Go on")
        plan = sheet(page).locator(".bulk-plan li")
        expect(plan.filter(has_text="skipped: permission prompt")).to_have_count(1)
        expect(plan.filter(has_text="will answer: Go on")).to_have_count(1)
        expect(plan.filter(has_text="will send as a message")).to_have_count(1)
        sheet(page).get_by_role("button", name="Send to 2").click()
        expect(sheet(page).locator(".bulk-state[data-done=ok]")).to_have_count(2)
        expect(toast(page, "Sent to 2")).to_be_visible()
        assert len(answers) == 1 and len(sends) == 1
        waiting = get(page, f"/api/agents/{refs['permission']}")["card"]
        assert waiting["word"] == "needs_permission"
        sheet(page).get_by_role("button", name="Close").click()
        page.get_by_role("button", name="Cancel").click()
        expect(page.locator(".inbox-bulk")).to_be_hidden()

        # a row being typed in stays where it is while others change around it
        page.set_viewport_size({"width": 1280, "height": 500})
        reply = row(page, refs["error"]).get_by_role("textbox", name="Reply")
        reply.scroll_into_view_if_needed()
        reply.fill("half a sentence")
        before = reply.bounding_box()
        step(page, 30, 5)
        wait_idle(page)
        expect(reply).to_be_focused()
        expect(reply).to_have_value("half a sentence")
        assert abs(reply.bounding_box()["y"] - before["y"]) <= 1

        reply.press("Enter")
        expect(row(page, refs["error"])).to_have_count(0)
        assert sends[-1] == {"text": "half a sentence"}

        # "Done" lets the row go although it was pressed inside it
        row(page, refs["hostile"]).get_by_role("button", name="Done").click()
        expect(row(page, refs["hostile"])).to_have_count(0)
        expect(toast(page, "Marked done")).to_be_visible()

        page.locator(".inbox .filter input").fill("host:nothing")
        expect(page.locator(".inbox-note")).to_contain_text("No row matches host:nothing.")
        page.get_by_role("button", name="Clear filter").click()
        expect(page.locator(".row").first).to_be_visible()


def test_a_phone_has_big_buttons_and_no_focused_confirm(app: App) -> None:
    with app.page(size=browser.PHONE) as (page, _):
        inbox(app, page)
        option = row(page, agent_refs()["permission"]).get_by_role("button", name="1 · Yes")
        assert option.bounding_box()["height"] >= 48
        option.tap()
        expect(sheet(page).get_by_role("button", name="Confirm")).to_be_visible()
        expect(sheet(page).get_by_role("button", name="Confirm")).not_to_be_focused()
        width = page.evaluate("() => [document.documentElement.scrollWidth, innerWidth]")
        assert width[0] <= width[1]
