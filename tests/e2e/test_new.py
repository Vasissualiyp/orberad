"""The form that starts an agent."""

from __future__ import annotations

import re

from playwright.sync_api import expect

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
        assert set(body) == {"kind", "cwd", "host", "prompt", "group"}, body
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
