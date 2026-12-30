"""Writing to an agent: the message box, its references and files, and what becomes of a message."""

from __future__ import annotations

import base64
import re

import pytest
from playwright.sync_api import expect

from agentctl_core.testing import browser
from agentctl_core.web.fixture import agent_refs

from .conftest import App, card, fault, get, open_agent, phone_page, step

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)

PASTED = re.compile(r"^pasted-\d{8}-\d{6}\.png$")

_DROP_CARD = """([ref, sid]) => {
  const data = new DataTransfer();
  data.setData('application/x-actl+json', JSON.stringify({kind: 'agent', payload: {ref, sid}}));
  const at = document.querySelector('.log-wrap, .chat-conv');
  for (const type of ['dragover', 'drop']) {
    at.dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer: data}));
  }
}"""

_PASTE_IMAGE = """bytes => {
  const data = new DataTransfer();
  data.items.add(new File([new Uint8Array(bytes)], 'image.png', {type: 'image/png'}));
  const event = new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true});
  document.querySelector('[data-composer]').dispatchEvent(event);
}"""


def send(page, text: str) -> None:
    box = page.locator("[data-composer]")
    box.fill(text)
    box.press("Enter")


def outbox_path(name: str) -> str:
    return f"/api/agents/{agent_refs()['unseen']}/outbox/{name}"


def open_box(page, name: str):
    open_agent(page, agent_refs()[name])
    page.locator(".turn").first.wait_for()
    return page.locator("[data-composer]")


def sent_bodies(page) -> list[dict]:
    """The bodies of the messages posted from now on."""
    bodies: list[dict] = []
    page.on(
        "request",
        lambda r: bodies.append(r.post_data_json) if r.url.endswith("/send") else None,
    )
    return bodies


def test_a_message_is_sent_and_answered(app: App) -> None:
    with app.page() as (page, _):
        ref = agent_refs()["marked"]
        open_box(page, "marked")
        held = []

        def hold(route) -> None:
            held.append(route)

        page.route("**/send", hold)
        send(page, "hello")
        expect(page.locator(".turn.pending .send-state")).to_have_text("Sending…")
        expect(page.locator("[data-composer]")).to_have_value("")
        expect(page.locator("[data-composer]")).to_be_focused()
        held[0].continue_()
        page.unroute("**/send")
        expect(page.locator(".turn.user").filter(has_text="hello")).to_have_count(1)
        step(page, seconds=10)
        expect(page.locator(".turn.assistant").last).to_contain_text("reply: hello")
        expect(page.locator(".turn.user").filter(has_text="hello")).to_have_count(1)
        expect(page.locator(".turn.pending")).to_have_count(0)
        # it finished under the reader's eyes: Done for a moment, then seen
        expect(page.locator(".pill").first).to_have_text("Idle")
        expect(card(page, ref).locator(".word")).to_have_text("Idle")


def test_shift_enter_is_a_new_line(app: App) -> None:
    with app.page() as (page, _):
        box = open_box(page, "marked")
        box.fill("a")
        box.press("Shift+Enter")
        box.press("b")
        box.press("Alt+Enter")
        box.press("c")
        assert box.input_value() == "a\nb\nc"


@pytest.mark.parametrize("error", ["500", "timeout"])
def test_a_message_that_fails_can_be_retried(app: App, error: str) -> None:
    with app.page() as (page, watch):
        watch.allow(r"50[04]")
        box = open_box(page, "marked")
        fault(page, "act", error)
        send(page, "once more")
        failed = page.locator(".turn.pending.failed")
        expect(failed).to_contain_text("Not sent")
        failed.get_by_role("button", name="Retry").click()
        expect(page.locator(".turn.pending.failed")).to_have_count(0)
        expect(page.locator(".turn.user").filter(has_text="once more")).to_have_count(1)
        expect(box).to_have_value("")


def test_edit_takes_a_failed_message_back(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"500")
        box = open_box(page, "marked")
        fault(page, "act", "500")
        send(page, "typo")
        page.get_by_role("button", name="Edit").click()
        expect(box).to_have_value("typo")
        expect(page.locator(".turn.pending")).to_have_count(0)


@pytest.mark.parametrize("size", [browser.DESKTOP, browser.PHONE], ids=["desktop", "phone"])
def test_a_refused_message_is_kept_and_uncovered(app: App, size) -> None:
    with app.page(size=size) as (page, watch):
        watch.allow(r"409")
        box = open_box(page, "marked")
        fault(page, "act", "stale")
        box.fill("too late")
        page.get_by_role("button", name="Send").click()
        expect(page.locator(".toast")).to_contain_text("The agent moved on")
        expect(page.locator(".turn.pending.failed")).to_contain_text("too late")
        box.fill("\n\n\nand long")
        toast, around = (page.locator(q).bounding_box() for q in (".toast", "[data-composer]"))
        assert toast["y"] + toast["height"] <= around["y"], "the toast covers the message"
        page.get_by_role("button", name="Edit").click()
        expect(box).to_have_value("too late\n\n\n\nand long")


def test_a_draft_stays_with_its_agent(app: App) -> None:
    with app.page() as (page, _):
        box = open_box(page, "marked")
        box.fill("not yet")
        open_agent(page, agent_refs()["unseen"])
        expect(box).to_have_value("")
        expect(page.locator(".outbox-chip")).to_have_text("Files (2)")
        page.locator(".outbox-chip").click()
        links = page.locator("a.outbox-row")
        expect(links.locator(".outbox-name")).to_have_text(["report.md", "results.csv"])
        expect(links.first).to_have_attribute("href", outbox_path("report.md"))
        expect(links.first).to_have_attribute("download", "")
        page.keyboard.press("Escape")
        open_agent(page, agent_refs()["marked"])
        expect(box).to_have_value("not yet")
        page.reload()
        expect(box).to_have_value("not yet")
        box.press("Enter")
        expect(page.locator(".turn.user").filter(has_text="not yet")).to_have_count(1)
        expect(page.locator(".turn.pending")).to_have_count(0)
        page.reload()
        page.locator(".turn").first.wait_for()
        expect(box).to_have_value("")


def test_references_are_completed_shown_and_expanded(app: App) -> None:
    with app.page() as (page, _):
        box = open_box(page, "marked")
        cards = {c["ref"]: c for c in get(page, "/api/fleet")["cards"]}
        lead = cards[agent_refs()["parent"]]
        box.press_sequentially("ask @lea")
        expect(page.locator(".refs-row").first).to_contain_text("lead")
        box.press("Enter")
        token = f"@agent:{lead['sid']}"
        expect(box).to_have_value(f"ask {token} ")
        expect(page.locator(".refs-pill")).to_contain_text("lead")
        box.press("Backspace")
        expect(box).to_have_value("ask ")
        expect(page.locator(".refs-pill")).to_have_count(0)
        # Escape closes the list only; the box keeps the focus
        box.press_sequentially("@lea")
        box.press("Escape")
        expect(page.locator(".refs-row")).to_have_count(0)
        expect(box).to_be_focused()
        box.fill("see ")
        page.evaluate(_DROP_CARD, [lead["ref"], lead["sid"]])
        expect(box).to_have_value(f"see {token} ")
        bodies = sent_bodies(page)
        box.press("Enter")
        expect(page.locator(".turn.user").filter(has_text="References:")).to_have_count(1)
        assert bodies[0]["text"].startswith(f"see {token}\n\nReferences:\n{token} = {lead['ref']} ")


def test_files_are_uploaded_before_the_message_goes(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"500")
        box = open_box(page, "marked")
        uploads: list[str] = []
        page.on("request", lambda r: uploads.append(r.url) if "/upload?" in r.url else None)
        bodies = sent_bodies(page)
        with page.expect_file_chooser():
            page.get_by_role("button", name="Attach files").click()
        page.locator(".composer-files").set_input_files(
            [
                {"name": "dot.png", "mimeType": "image/png", "buffer": PNG},
                {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"notes"},
            ]
        )
        expect(page.locator(".chip-file")).to_have_count(2)
        expect(page.locator(".chip-file-thumb")).to_have_count(1)
        page.get_by_role("button", name="Remove notes.txt").click()
        page.evaluate(_PASTE_IMAGE, list(PNG))
        expect(page.locator(".chip-file-name").last).to_have_text(PASTED)
        box.fill("look")
        fault(page, "upload", "500")
        box.press("Enter")
        failed = page.locator(".chip-file[data-state=failed]")
        expect(failed).to_have_count(1)
        expect(box).to_have_value("look")
        assert not bodies, "nothing is sent while a file is missing"
        failed.get_by_role("button", name="Retry").click()
        expect(page.locator(".chip-file[data-state=done]")).to_have_count(1)
        uploads.clear()
        box.press("Enter")
        expect(page.locator(".chip-file")).to_have_count(0)
        expect(box).to_have_value("")
        assert len(uploads) == 1 and "dir=" in uploads[0]
        body = bodies[0]
        assert [a["mime"] for a in body["attachments"]] == ["image/png", "image/png"]
        assert body["text"].startswith("look\n\n[attached files: .uploads/")


def test_on_a_phone_enter_is_a_new_line_and_taps_complete_and_attach(app: App) -> None:
    with phone_page(app) as (page, _):
        box = open_box(page, "marked")
        box.tap()
        box.press_sequentially("one")
        box.press("Enter")
        box.press_sequentially("two")
        expect(box).to_have_value("one\ntwo")
        box.press_sequentially(" @lea")
        page.locator(".refs-row").first.tap()
        expect(page.locator(".refs-pill")).to_contain_text("lead")
        expect(box).to_be_focused()
        page.get_by_role("button", name="Attach files").tap()
        expect(page.get_by_role("menuitem")).to_have_text(["Photo", "File"])
