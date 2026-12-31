"""What a plugin adds around the message box, its own page, start sources and route, in a
browser."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

from orberad.web.fixture import agent_refs

from .test_seams_browser import SIZES, paired

ENTRIES = "sample_ext.d:CONTRIBUTOR"


def origin(page) -> str:
    return page.url.split("/app/", 1)[0]


def posted(page, ending: str) -> list[dict]:
    bodies: list[dict] = []
    page.on(
        "request",
        lambda r: bodies.append(r.post_data_json) if r.url.endswith(ending) else None,
    )
    return bodies


@pytest.mark.parametrize("size", SIZES)
def test_send_finishes_what_a_slot_is_recording(size: str) -> None:
    with paired(size, ENTRIES) as page:
        page.goto(f"{origin(page)}/app/agents/{agent_refs()['marked']}")
        page.locator(".turn").first.wait_for()
        sent = posted(page, "/send")
        composer = page.locator(".composer")
        send = composer.get_by_role("button", name="Send")
        box = page.locator("[data-composer]")
        expect(send).to_be_disabled()
        composer.get_by_role("button", name="Dictate").click()
        expect(composer.get_by_test_id("sample-recording")).to_have_text("Recording…")
        send.click()
        expect(box).to_have_value("")
        expect(composer.get_by_test_id("sample-recording")).to_have_text("")
        expect(send).to_be_disabled()
        assert [body["text"] for body in sent] == ["spoken words"]

        composer.get_by_role("button", name="Break").click()
        box.fill("keep me")
        send.click()
        expect(page.locator(".toast").filter(has_text="Not sent")).to_be_visible()
        expect(box).to_have_value("keep me")
        assert len(sent) == 1
        send.click()  # without the part that failed
        expect(box).to_have_value("")
        assert sent[-1]["text"] == "keep me"


@pytest.mark.parametrize("size", SIZES)
def test_a_start_source_fills_the_form_and_the_prompt_takes_a_slot(size: str) -> None:
    with paired(size, ENTRIES) as page:
        page.goto(f"{origin(page)}/app/new")
        row = page.get_by_role("group", name="Templates")
        old = row.get_by_role("button", name="Old draft")
        expect(old).to_have_attribute("aria-disabled", "true")
        expect(old).to_contain_text("its folder is gone")
        row.get_by_role("button", name="Release notes").click()
        prompt = page.locator(".new-prompt")
        expect(prompt).to_have_value("Write the release notes.")
        expect(page.get_by_label("Worktree")).to_have_value("notes")
        expect(page.locator(".new-sources [role=status]")).to_contain_text("Release notes")
        prompt.fill("my own words")
        row.get_by_role("button", name="Release notes").click()
        expect(page.locator(".new-sources [role=status]")).to_contain_text("prompt was kept")
        expect(prompt).to_have_value("my own words")

        sent = posted(page, "/api/new")
        page.locator(".new-prompt-actions").get_by_role("button", name="Dictate").click()
        page.get_by_role("button", name="Start agent").click()
        page.wait_for_url(re.compile(r"/app/agents/box1/"))
        assert sent[0]["prompt"] == "my own words spoken words"
        assert sent[0]["via"] == "click"  # the mark outlives the wait for the hook


def test_a_late_answer_for_no_group_does_not_put_back_its_start_chips() -> None:
    with paired("desktop", ENTRIES) as page:
        # the answer for the form as it was comes after the one for the group chosen since
        page.add_init_script("""{
          const fetch = window.fetch;
          window.fetch = (url, ...rest) => {
            const late = String(url).includes('/api/new/choices') && !/group=[^&]/.test(url);
            const wait = new Promise((done) => setTimeout(done, late ? 1500 : 0));
            return wait.then(() => fetch(url, ...rest));
          };
        }""")
        page.goto(f"{origin(page)}/app/new")
        row = page.get_by_role("group", name="Templates")
        notes = row.get_by_role("button", name="Release notes")
        expect(notes).to_have_attribute("title", "for no group")
        page.get_by_role("radio", name="Codex").check(force=True)
        group = page.get_by_role("combobox", name="Group", exact=True)
        chosen = group.locator("option").nth(1).get_attribute("value")
        group.select_option(chosen)
        expect(notes).to_have_attribute("title", f"for {chosen}")
        page.wait_for_timeout(2000)  # the late answer has come
        expect(notes).to_have_attribute("title", f"for {chosen}")


def test_a_plugins_own_page_starts_like_the_shell() -> None:
    with paired("desktop", ENTRIES) as page:
        page.goto(f"{origin(page)}/x/sample-d/")
        expect(page.get_by_test_id("sample-page")).to_have_text(
            re.compile(r"^owner open [1-9]\d* agents, 0 failed$")
        )
        expect(page.locator(".rail")).to_have_count(0)


@pytest.mark.parametrize("size", SIZES)
def test_a_plugin_page_has_its_icon_and_its_route(size: str) -> None:
    with paired(size, ENTRIES) as page:
        if size == "desktop":
            expect(page.locator('.rail [data-page="sample-d-glyph"] .icon-text')).to_have_text("⌂")
            mask = page.locator('.rail [data-page="sample-d-mask"] .icon-mask')
            image = mask.evaluate("e => getComputedStyle(e).maskImage")
            assert image.endswith('/lamp.svg")')
        page.goto(f"{origin(page)}/app/x/sample-d-glyph/loc/a%20b?room=hall&turn=t1")
        shown = page.get_by_test_id("sample-route")
        expect(shown).to_have_text(json.dumps(["loc/a b", {"room": "hall"}], separators=(",", ":")))
        page.evaluate(
            "async () => (await import('@orberad/sdk')).nav.go('/app/x/sample-d-glyph?room=attic')"
        )
        expect(shown).to_have_text('["",{"room":"attic"}]')
