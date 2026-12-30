"""The page over the real server: real agent records, the fake harness in a real tmux, and only
the features that the server names."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.model.types import Actor, Answer, StartSpec
from agentctl_core.testing import browser, web

from .conftest import menu_item, sheet, toast

TESTS = Path(__file__).resolve().parents[1]


@pytest.fixture
def agent(
    real_tmux_bin: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> Iterator[tuple[str, str]]:
    """(reference, directory) of a fake agent, on the tmux socket of the test's own home."""
    monkeypatch.setattr(records, "_current", None)  # built from this test's environment
    # whatever the page asks for, no real harness may start: a stand-in comes first on the path
    stub = tmp_path / "bin" / "claude"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\nexec sleep 60\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    context = records.context()
    try:
        spec = StartSpec(kind="fake", cwd=str(tmp_path), actor=Actor("cli", human=True))
        yield f"box1/{agents.start(spec).key}", str(tmp_path)
    finally:
        context.tmux().kill_server()


def _say(page: Any, text: str) -> None:
    box = page.get_by_role("textbox", name="Message")
    box.fill(text)
    box.press("Enter")


def test_the_page_over_the_real_server(agent: tuple[str, str]) -> None:
    ref, folder = agent
    with web.ServerProcess() as server, browser.browser_page() as page:
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        expect(page.locator(f'.card[data-ref="{ref}"]')).to_be_visible()
        # the real server has machines and groups now, and nothing complains on the way
        for offered in ("hosts", "groups"):
            expect(page.locator(f'.rail [data-page="{offered}"]')).to_have_count(1)
        expect(page.locator(".list .sec-head")).to_have_count(0)
        expect(toast(page)).to_have_count(0)

        page.locator(f'.card[data-ref="{ref}"]').click()
        expect(page.locator(".chat-title")).to_have_text(re.compile(r"\S"))
        expect(page.locator(".composer-attach")).to_be_visible()
        _say(page, "hello")
        expect(page.locator(".turns")).to_contain_text("reply: hello")
        browser.assert_clean(watch)

        # the New form, with the real server's groups
        watch.allow("501")  # asked for by what the person types
        page.goto(f"{server.url}app/new")
        page.get_by_role("radio", name="Fake").wait_for(state="attached")
        group = page.get_by_role("combobox", name="Group", exact=True)
        expect(group).to_be_visible()
        expect(group).to_have_value("")  # automatic
        page.get_by_role("radio", name="Fake").check(force=True)
        page.get_by_role("combobox", name="Directory").fill(folder)
        with page.expect_request("**/api/new") as sent:
            page.get_by_role("button", name="Start agent").click()
        assert sent.value.post_data_json["kind"] == "fake"
        page.wait_for_url(re.compile(r"/app/agents/box1/"))
        expect(toast(page, "Agent started")).to_be_visible()
        # before its first turn a new agent's conversation is empty, not missing
        expect(page.locator(".chat")).not_to_contain_text("not found")

        page.locator(f'.card[data-ref="{ref}"]').click(button="right")
        menu_item(page, "Kill agent…").click()
        confirm = sheet(page).get_by_role("textbox")
        if confirm.count():
            confirm.fill(sheet(page).locator("label").inner_text().split()[1])  # "Type <sid> to …"
        sheet(page).get_by_role("button", name="Kill agent").click()
        expect(page.locator(f'.card[data-ref="{ref}"]')).to_have_count(0)
        browser.assert_clean(watch)


def test_a_message_with_a_reference_shows_once_and_an_equal_one_beside_it(
    agent: tuple[str, str],
) -> None:
    path = os.pathsep.join(filter(None, [str(TESTS), os.environ.get("PYTHONPATH")]))
    env = {"PYTHONPATH": path, "ACTL_CONTRIB": "sample_ext.h:CONTRIBUTOR"}
    with web.ServerProcess(env=env) as server, browser.browser_page() as page:
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        page.goto(f"{server.url}app/agents/{agent[0]}")
        mine = page.locator(".turn.user").filter(has_text="see @job:7")
        for count in (1, 2):  # the same words twice are two messages
            _say(page, "see @job:7")
            held = page.locator(".turn.user:not(.pending)").filter(has_text="data of job 7")
            expect(held).to_have_count(count, timeout=15_000)
            expect(page.locator(".turn.pending")).to_have_count(0)
            expect(mine).to_have_count(count)
        browser.assert_clean(watch)


SIZES = [
    {"label": "S", "description": "small and cheap"},
    {"label": "M", "description": "the usual"},
    {"label": "L", "description": "for big jobs"},
]
TWO_PARTS = [
    {
        "question": "Which colour?",
        "header": "Colour",
        "options": [{"label": "red"}, {"label": "blue"}],
    },
    {"question": "How tall?", "header": "Height", "options": [{"label": "short"}]},
]


def _answered(page: Any, said: str, press: Any) -> dict[str, Any]:
    """Press what answers the prompt and wait for the agent's reply; the body that was posted."""
    with page.expect_request("**/answer") as sent:
        press()
    expect(page.locator(".turns")).to_contain_text(said)
    return sent.value.post_data_json


def _waiting(ref: str, text: str) -> Any:
    """The record once the agent asks `text`."""
    key = ref.partition("/")[2]
    for _ in range(100):
        rec = records.fetch(key)
        if rec.question and rec.question.parts[0].text == text:
            return rec
        time.sleep(0.1)
    raise AssertionError(f"the agent did not ask {text!r}")


def test_every_prompt_is_answered_from_the_page(agent: tuple[str, str]) -> None:
    ref, _ = agent
    with web.ServerProcess() as server, browser.browser_page() as page:
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        page.locator(f'.card[data-ref="{ref}"]').click()
        banner = page.locator(".chat .answer")

        # a permission prompt: yes, then no, each confirmed; the body names number and label
        for tool, option, said in (
            ("Bash", "1 · Yes", "permission: 1"),
            ("Write", "3 · No", "permission: 3"),
        ):
            _say(page, f"/perm {tool}")
            banner.get_by_role("button", name=option).click()
            body = _answered(
                page, said, lambda: sheet(page).get_by_role("button", name="Confirm").click()
            )
            number, label = option.split(" · ")
            assert (body["choice"], body["label"]) == (number, label) and body["expect_since"]

        # one part: a choice, or typed
        _say(page, "/ask Which one?|A|B")
        body = _answered(
            page, "answer: B", lambda: banner.get_by_role("button", name="2 · B").click()
        )
        assert body["parts"] == [{"key": "q0", "values": ["B"]}]
        _say(page, "/ask Name it?|A|B")
        typed = banner.get_by_role("textbox", name="Or type an answer")
        typed.fill("zed")
        body = _answered(page, "answer: zed", lambda: typed.press("Enter"))
        assert body["parts"] == [{"key": "q0", "text": "zed"}]

        # several choices: every option with its description
        sizes = [{"question": "Which sizes?", "multiSelect": True, "options": SIZES}]
        _say(page, f"/ask {json.dumps(sizes)}")
        for option in SIZES:
            expect(banner.get_by_text(option["description"])).to_be_visible()
        banner.get_by_role("checkbox", name=re.compile(r"1 · S")).check()
        banner.get_by_role("checkbox", name=re.compile(r"3 · L")).check()
        send = banner.get_by_role("button", name="Send answer")
        body = _answered(page, "answer: S, L", send.click)
        assert body["parts"][0]["values"] == ["S", "L"]

        # several parts: a choice in one, a typed answer in the other
        _say(page, f"/ask {json.dumps(TWO_PARTS)}")
        banner.get_by_role("radio", name=re.compile(r"2 · blue")).check()
        banner.locator(".answer-part").nth(1).get_by_role("textbox").fill("tall")
        body = _answered(page, "answer: blue; tall", send.click)
        assert [part["key"] for part in body["parts"]] == ["q0", "q1"]

        # a prompt that changed meanwhile is refused, and the new one is shown
        _say(page, "/ask Pick?|X|Y")
        old = _waiting(ref, "Pick?")
        person = Actor("cli", human=True)

        def change_first(route: Any) -> None:
            agents.answer(
                old,
                Answer(parts=({"key": "q0", "values": ["X"]},)),
                actor=person,
                expect_since=old.state_since,
            )
            agents.send(old.key, "/ask Next?|P|Q", actor=person)
            _waiting(ref, "Next?")
            route.continue_()

        watch.allow("409")
        page.route("**/answer", change_first, times=1)
        banner.get_by_role("button", name="2 · Y").click()
        expect(banner.get_by_role("button", name="2 · Q")).to_be_visible()
        expect(page.locator(".turns")).to_contain_text("answer: X")
        expect(page.locator(".turns")).not_to_contain_text("answer: Y")
        browser.assert_clean(watch)


def test_a_setting_is_saved_on_the_real_server(agent: tuple[str, str]) -> None:
    with web.ServerProcess() as server, browser.browser_page() as page:
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        page.goto(f"{server.url}app/settings")
        part = page.locator('.setting-part[data-owner="web"]')
        field = part.locator('[data-setting="web.threads"] input')
        field.fill("8")
        part.get_by_role("button", name="Save").click()
        expect(toast(page, "Saved")).to_be_visible()
        page.reload()
        expect(field).to_have_value("8")
        # what decides where the server listens or who signs in is the config file's alone
        port = part.locator('[data-setting="web.port"]')
        expect(port.locator("input")).to_be_disabled()
        expect(port).to_contain_text("Can only be changed in the config file")
        core = page.locator('.setting-part[data-owner="core"]')
        expect(core.locator("input:enabled")).to_have_count(0)
        expect(core.get_by_role("button", name="Save")).to_have_count(0)
        browser.assert_clean(watch)
