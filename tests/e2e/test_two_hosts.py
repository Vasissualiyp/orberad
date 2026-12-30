"""The web page on the real backend, over two machines: box1 and box2 behind a stand-in ssh."""

from __future__ import annotations

import shlex
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect

from agentctl_core.testing import browser, twohosts, web

from .conftest import App, card, get, menu_item, open_agent, post, sheet, toast


@pytest.fixture
def two(tmp_path: Path, real_tmux_bin: str) -> Iterator[tuple[twohosts.TwoHosts, App]]:
    th = twohosts.make(tmp_path / "two")
    server = None
    try:
        server = web.ServerProcess(env=th.env["box1"])
        app = App(th.env["box1"], server)
        yield th, app
    finally:
        if server is not None:
            server.stop()
        th.stop()
    for watch in app.watches:
        browser.assert_clean(watch)


def within(seconds: float, what: str, look: Callable[[], Any]) -> None:
    deadline = time.monotonic() + seconds
    while not look():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.2)


def start(th: twohosts.TwoHosts, prompt: str) -> str:
    args = ("new", "--host", "box2", "-k", "fake", "-C", "~", prompt)
    return th.json(*args)["card"]["ref"]


@pytest.mark.timeout(180)
def test_an_agent_of_another_machine_is_like_a_local_one(
    two: tuple[twohosts.TwoHosts, App],
) -> None:
    th, app = two
    a, b = start(th, "hello"), start(th, "second")
    with app.page() as (page, watch):
        expect(card(page, a)).to_be_visible(timeout=15_000)
        open_agent(page, a)
        replies = page.locator(".turn.assistant")
        expect(replies.filter(has_text="reply: hello")).to_be_visible(timeout=15_000)

        composer = page.locator("[data-composer]")
        composer.fill("ping")
        composer.press("Enter")
        # through the stream's polling of a remote agent
        expect(replies.last).to_contain_text("reply: ping", timeout=15_000)

        post(page, "/api/groups", {"op": "new", "name": "lab"})
        lab = next(g["id"] for g in get(page, "/api/groups")["groups"] if g["name"] == "lab")
        post(page, "/api/groups", {"op": "set", "ids": [a], "group": lab})
        cards = lambda: {c["ref"]: c for c in get(page, "/api/fleet?all=1")["cards"]}  # noqa: E731
        within(10, "the group", lambda: cards()[a].get("group_id") == lab)
        # the list is flat: a's row lies under the header of lab, the nearest one above it
        row = page.locator(f'li:has(.card[data-ref="{a}"])')
        head = row.locator('xpath=preceding-sibling::li[contains(@class, "sec")][1]')
        expect(head).to_have_attribute("data-group", lab)

        # the state is polled: a kill from a page that still shows an older one is refused as stale
        expect(page.locator(".pill")).to_have_text("Idle", timeout=15_000)
        page.get_by_role("button", name="Agent actions").click()
        menu_item(page, "Kill agent…").click()
        sheet(page).get_by_role("button", name="Kill agent").click()
        expect(page.locator(".pill")).to_have_text("Ended", timeout=15_000)

        # what the open page still asks box2 for is answered 502 host_down; nothing else may fail
        watch.allow(r"status of 502 \(Bad Gateway\) \[http://127\.0\.0\.1:\d+/api/agents/box2/")
        th.set_down("box2", True)
        expect(card(page, b)).to_contain_text("offline", timeout=20_000)  # the host-offline badge
        hosts = {row["name"]: row for row in get(page, "/api/hosts")["hosts"]}
        assert hosts["box2"]["up"] is False and hosts["box1"]["up"] is True


def unseen_ssh(th: twohosts.TwoHosts) -> None:
    """From now on the stand-in ssh is no ssh that box2 can see: its requests have no mark."""
    script = th.root / "bin" / "ssh"
    code = (
        "import sys; from agentctl_core.testing import fakessh as f; "
        "f.RELAY_MARK = f.RELAY_MARK / 'none'; sys.exit(f.main())"
    )
    script.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -P -c "{code}" "$@"\n')


@pytest.mark.timeout(180)
def test_why_another_machine_believes_no_person_is_readable_on_a_phone(
    two: tuple[twohosts.TwoHosts, App],
) -> None:
    th, app = two
    ref = start(th, "/perm Bash")
    with app.page(size=browser.PHONE) as (page, watch):
        open_agent(page, ref)
        allow = page.get_by_role("button", name="1 · Yes")
        expect(allow).to_be_visible(timeout=20_000)
        unseen_ssh(th)
        watch.allow(r"status of 403 \(Forbidden\) \[http://127\.0\.0\.1:\d+/api/agents/box2/")
        allow.click()
        sheet(page).get_by_role("button", name="Confirm").click()
        said = toast(page, "box2 cannot tell that a person sent this")
        expect(said).to_contain_text("accept_relayed_people")
        box = said.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
        assert said.evaluate("(e) => e.scrollWidth <= e.clientWidth")
