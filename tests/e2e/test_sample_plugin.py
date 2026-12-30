"""The plugin of tests/sample_plugin in a real browser over the real server with a fake agent:
its panel is added, dragged, kept and reloaded, its event and its note arrive, and without the
plugin the pane stays and says what is missing."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from agentctl_core.auth.pairing import Pairing
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Event
from agentctl_core.testing import browser, plugins, web
from agentctl_core.web.cmd import new_pairing

from .conftest import get, mouse_drag
from .test_real import agent  # noqa: F401 - the fixture of a real, fake-harness agent
from .test_timeline_more import _TEXTS

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module

TREE = Path(__file__).resolve().parent.parent / "sample_plugin"


def _counter(page: Any) -> Any:
    return page.locator('section.wsp[data-type="tally.counter"]').first


def _saved(page: Any) -> list[dict[str, Any]]:
    """Every workspace as the server has it."""
    return get(page, "/api/workspaces")["workspaces"]


def _leaves(node: dict[str, Any]) -> list[dict[str, Any]]:
    if node.get("type") == "split":
        return _leaves(node["a"]) + _leaves(node["b"])
    return [node]


def _kept(page: Any, name: str = "Main") -> list[tuple[str, dict[str, Any]]]:
    [ws] = [w for w in _saved(page) if w["name"] == name]
    return [(leaf["panel"], leaf["state"]) for leaf in _leaves(ws["root"])]


def _until_kept(page: Any, n: int, first: str) -> None:
    for _ in range(50):
        found = _kept(page)
        if found[0][0] == first and ("tally.counter", {"n": n}) in found:
            return
        page.wait_for_timeout(100)
    raise AssertionError(_kept(page))


def test_the_plugin_from_the_palette_to_the_timeline_and_without_it(
    agent: tuple[str, str],  # noqa: F811
) -> None:
    ref, _ = agent
    home = Path(os.environ["ACTL_HOME"])
    plugins.home_with(TREE, home)
    notes = Paths.from_env().plugin_state_dir / "tally" / "notes.json"

    with web.ServerProcess() as server, browser.browser_page() as page:
        watch = browser.watch_console(page)
        page.add_init_script(_TEXTS)
        browser.paired_page(server, page)

        # the panel: a tile of Edit mode, dropped into the right margin
        # the notification client starts a moment after the page and says that someone looks
        with page.expect_response(lambda r: r.url.endswith("/api/notify/presence")):
            page.goto(f"{server.url}app/workspaces")
        page.locator(".wsp").first.wait_for()
        page.locator('.ws-mode [data-mode="edit"]').click()
        area = page.locator(".ws-area").bounding_box()
        margin = (area["x"] + area["width"] - 8, area["y"] + area["height"] / 2)
        mouse_drag(page, page.locator('.ws-tile[data-type="tally.counter"]'), margin)
        counter = _counter(page)
        expect(counter).to_contain_text("Counted 0")
        counter.get_by_role("button", name="Count", exact=True).click()
        expect(counter).to_contain_text("Counted 1")
        # its note reaches the person, who is looking at the page
        expect(page.locator(".toast").filter(has_text="Counted to 1")).to_be_visible()

        # dragged by its header to the left edge of the first pane, saved and reloaded
        first = page.locator(".wsp").first.bounding_box()
        left = (first["x"] + 12, first["y"] + first["height"] / 2)
        mouse_drag(page, counter.locator(".wsp-t"), left)
        _until_kept(page, 1, first="tally.counter")
        page.reload()
        expect(_counter(page)).to_contain_text("Counted 1")
        assert (
            _counter(page).bounding_box()["x"] < page.locator(".wsp").nth(0).bounding_box()["x"] + 9
        )
        assert [k for k, _ in JsonStore(notes).read()["notes"]].count("tally.ping") == 1

        # the template it brings
        page.locator(".ws-pick").click()
        page.get_by_role("button", name="Counter board").click()
        expect(page.locator(".wsp")).to_have_count(1)
        expect(_counter(page)).to_contain_text("Counted 0")

        # its event on the timeline and in the agent's history, and its switch among the
        # notifications; one older count stands alone, so that its glyph is what is drawn
        Journal(Paths.from_env().journal_dir).append(
            Event("x.tally.count", {"n": 9}, ts=iso(time.time() - 7200), scope=ref)
        )
        page.goto(f"{server.url}app/agents/{ref}")
        page.get_by_role("tab", name="History").click()
        expect(page.locator(".phist")).to_contain_text("Tally count · n 1")
        page.goto(f"{server.url}app/timeline")
        page.locator(f'.tl-lab.lane[data-ref="{ref}"]').wait_for()
        page.wait_for_function("() => window.__texts.has('T')")
        page.goto(f"{server.url}app/notifications")
        expect(page.get_by_role("switch", name="Tally counted")).to_be_checked()
        browser.assert_clean(watch)

    (Paths.from_env().config_d / "10-plugins.toml").write_text("", encoding="utf-8")
    with web.ServerProcess() as server, browser.browser_page(viewport=browser.DESKTOP) as page:
        watch = browser.watch_console(page)
        # the machine has a paired device by now, so the server prints no link: make one
        code = new_pairing(Pairing(Paths.from_env()), server.url.rstrip("/"), name="", role="owner")
        browser.paired_page(server, page, code["link"])
        page.goto(f"{server.url}app/workspaces")
        page.locator(".wsp").first.wait_for()
        page.locator(".ws-pick").click()
        page.locator(".ws-row-open", has_text="Main").click()
        expect(_counter(page).locator(".ws-missing")).to_contain_text("“tally.counter”")
        # another change is saved, and what the plugin's pane kept stays as it was
        page.locator('.ws-mode [data-mode="edit"]').click()
        page.locator('.ws-tile[data-type="inbox"]').click()
        for _ in range(50):
            if ("inbox", {}) in _kept(page):
                break
            page.wait_for_timeout(100)
        assert ("tally.counter", {"n": 1}) in _kept(page), _kept(page)
        browser.assert_clean(watch)
