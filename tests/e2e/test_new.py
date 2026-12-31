"""The form that starts an agent."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from orberad.testing import browser

from .conftest import App, mouse_drag, toast

# a card to drag: the New page holds none, so the test makes a source of its own
_SOURCE = """async (ref) => {
  const sdk = await import('@orberad/sdk');
  const card = sdk.state.get().fleet.cards[ref];
  const source = document.createElement('button');
  source.className = 'drag-source';
  source.textContent = card.sid;
  source.addEventListener('pointerdown', (event) => sdk.dnd.start('agent', card, event));
  document.querySelector('.new-form').prepend(source);
  return card.sid;
}"""


def _open(page, app: App, query: str = "") -> None:
    page.goto(f"{app.url}app/new{query}")
    page.get_by_role("radio", name="Fake").wait_for(state="attached")  # the choices have come


def test_paths_complete_and_a_start_sends_what_was_filled_in(app: App) -> None:
    with app.page() as (page, _):
        ref = page.locator(".card").first.get_attribute("data-ref")
        _open(page, app, "?group=g-docs")
        expect(page.get_by_role("combobox", name="Group", exact=True)).to_have_value("g-docs")

        box = page.get_by_role("combobox", name="Directory")
        box.click()
        box.fill("~/s")
        box.press("Tab")
        expect(box).to_have_value("~/src/")
        box.press_sequentially("d")
        box.press("Tab")  # demo-project and docs: the list stays
        expect(page.locator(".new-dirs [role=option]")).to_have_count(2)
        box.press("ArrowDown")
        box.press("ArrowDown")
        box.press("Enter")
        expect(box).to_have_value("~/src/docs")
        box.fill("~/src/brand")
        expect(page.get_by_text("New folder brand will be created")).to_be_visible()
        box.press("Alt+Backspace")
        expect(box).to_have_value("~/src/")
        box.fill("~/src/docs")
        box.press("Escape")

        sid = page.evaluate(_SOURCE, ref)
        prompt = page.get_by_label("Prompt")
        mouse_drag(page, page.locator(".drag-source"), prompt)
        expect(prompt).to_have_value(f"@agent:{sid} ")

        with page.expect_request("**/api/new") as sent:
            prompt.press("Enter")  # the rule of the message box: Enter sends
        body = sent.value.post_data_json
        assert set(body) == {"kind", "cwd", "host", "prompt", "group", "via"}, body
        assert body["via"] == "key" and sent.value.headers["x-orberad-via"] == "key"
        assert body["cwd"] == "~/src/docs" and body["group"] == "g-docs"
        assert f"@agent:{sid} = " in body["prompt"]  # the reference was expanded
        page.wait_for_url(re.compile(r"/app/agents/box1/"))
        expect(toast(page, "Agent started")).to_be_visible()

        # the directory just used is offered first
        _open(page, app)
        box.fill("")
        box.click()
        expect(page.locator(".new-dirs [role=option]").first).to_contain_text("/src/docs")


def test_a_past_session_is_resumed(app: App) -> None:
    with app.page() as (page, _):
        _open(page, app)
        page.get_by_role("radio", name="Resume").check(force=True)
        expect(page.get_by_label("Prompt")).to_be_hidden()
        expect(page.get_by_role("combobox", name="Directory")).to_be_hidden()
        page.get_by_role("button", name="Start agent").click()
        expect(page.get_by_text("Choose the session to resume.")).to_be_visible()
        page.get_by_role("radio", name=re.compile("Trace a slow start")).check()
        with page.expect_request("**/api/new") as sent:
            page.get_by_role("button", name="Start agent").click()
        body = sent.value.post_data_json
        assert body["resume"] == "session-past-1" and body["cwd"].endswith("/demo-project")
        assert "prompt" not in body
        page.wait_for_url(re.compile(r"/app/agents/box1/"))


def _started(page, press) -> dict:
    """Press what starts; the body of the request, once the new agent's chat is open."""
    with page.expect_response("**/api/new") as answer:
        press()
    assert answer.value.json()["card"]["started_by"] == "person"
    page.wait_for_url(re.compile(r"/app/agents/box1/"))
    return answer.value.request.post_data_json


@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_every_way_a_person_starts_carries_the_mark(app: App, size: str) -> None:
    phone = size == "phone"
    with app.page(size=browser.PHONE if phone else browser.DESKTOP) as (page, _):

        def filled():
            _open(page, app)
            page.get_by_role("radio", name="Fake").check(force=True)
            box = page.get_by_role("combobox", name="Directory")
            box.fill("~/src/docs")
            box.press("Escape")  # the list of directories
            return box

        filled()
        start = page.get_by_role("button", name="Start agent")
        assert _started(page, start.tap if phone else start.click)["via"] == "click"
        box = filled()
        # Enter in a field, a phone keyboard's "go": the browser clicks Start itself
        assert _started(page, lambda: box.press("Enter"))["via"] == "click"
        filled()
        name = page.get_by_label("Name")
        assert _started(page, lambda: name.press("Enter"))["via"] == "click"
        filled()
        start = page.get_by_role("button", name="Start agent")
        start.focus()
        assert _started(page, lambda: page.keyboard.press("Space"))["via"] == "click"
        filled()
        prompt = page.get_by_label("Prompt")
        prompt.fill("tidy the docs")
        # without a keyboard Enter is a new line in the prompt, and Ctrl+Enter still sends
        keys = "Control+Enter" if phone else "Enter"
        assert _started(page, lambda: prompt.press(keys))["via"] == "key"


SCRIPTS = {
    "requestSubmit": "document.querySelector('.new-form').requestSubmit()",
    "click": "document.querySelector('.new-start').click()",
    "keydown": "document.querySelector('.new-prompt').dispatchEvent("
    "new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}))",
    # a person's click that starts nothing leaves no mark for a script to use
    "after a click that started nothing": "document.querySelector('.new-form').requestSubmit()",
}


@pytest.mark.parametrize("how", SCRIPTS)
def test_a_script_starts_nothing(app: App, how: str) -> None:
    with app.page() as (page, watch):
        watch.allow("403")
        _open(page, app)
        page.get_by_role("radio", name="Fake").check(force=True)
        box = page.get_by_role("combobox", name="Directory")
        box.fill("~/src/docs")
        box.press("Escape")
        page.get_by_label("Prompt").fill("tidy the docs")
        if how == "after a click that started nothing":
            box.fill("")
            box.press("Escape")
            page.get_by_role("button", name="Start agent").click()
            expect(page.locator(".new-form [role=alert]:visible")).to_have_count(1)
            box.fill("~/src/docs")
            box.press("Escape")
        with page.expect_response("**/api/new") as answer:
            page.evaluate(SCRIPTS[how])
        assert answer.value.status == 403
        assert "via" not in answer.value.request.post_data_json
        expect(page.get_by_text("That needs a click or a key from you.")).to_be_visible()
        assert "/app/new" in page.url
