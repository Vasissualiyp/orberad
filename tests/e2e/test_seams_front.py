"""A plugin's drag kind and file drops, its sections, view of the fleet, machine badges and page
command, in a browser."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from orberad.web.fixture import agent_refs

from .test_seams_browser import SIZES, paired

ENTRIES = "sample_ext.f:CONTRIBUTOR"
LAST = "() => window.__dropped.at(-1) ?? null"


def origin(page) -> str:
    return page.url.split("/app/", 1)[0]


def drag(page, source, target) -> None:
    """With the mouse, from the middle of one to the middle of the other."""
    start = source.bounding_box()
    end = target.bounding_box()
    page.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
    page.mouse.down()
    page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2, steps=8)
    page.mouse.up()


def test_a_plugins_thing_is_dropped_on_boxes_rows_and_the_graph() -> None:
    ref = agent_refs()["stream"]
    with paired("desktop", ENTRIES) as page:
        page.goto(f"{origin(page)}/app/agents/{ref}")
        page.locator(".turn").first.wait_for()
        job = page.get_by_role("button", name="Job one")
        box = page.locator("[data-composer]")
        drag(page, job, box)
        expect(box).to_have_value("@job:j1 ")
        pill = page.locator(".composer .refs-pill")
        expect(pill).to_contain_text("Report")
        box.press("Backspace")
        expect(box).to_have_value("")
        expect(pill).to_have_count(0)

        row = page.locator(f'.card[data-ref="{ref}"]')
        drag(page, job, row)
        assert page.evaluate(LAST)["ref"] == ref
        head = page.locator(".sec[data-group]").first
        drag(page, job, head.locator(".sec-head"))
        assert page.evaluate(LAST)["group"] == head.get_attribute("data-group")

        read = page.locator(".tool summary").filter(has_text="src/app.py").first
        read.scroll_into_view_if_needed()
        drag(page, read, page.locator("[data-sample-files]"))
        dropped = page.evaluate(LAST)
        assert dropped["kind"] == "agent-file"
        assert dropped["payload"] == {"ref": ref, "path": "src/app.py"}

        unseen = agent_refs()["unseen"]
        page.goto(f"{origin(page)}/app/agents/{unseen}")
        page.get_by_role("button", name=re.compile(r"^Files \(2\)")).click()
        drag(page, page.locator(".outbox-row").first, page.locator("[data-sample-files]"))
        assert page.evaluate(LAST)["payload"]["path"].startswith(".orberad/outbox/")


def test_a_plugins_thing_is_dropped_on_a_node_and_a_group_of_the_graph() -> None:
    with paired("desktop", ENTRIES) as page:
        job = page.get_by_role("button", name="Job one")
        expect(job).to_be_visible()
        # the graph has no list beside it: the thing is dragged from a button of the test's own
        page.get_by_role("button", name="Views").click()
        page.get_by_role("menuitem", name="Graph").click()
        page.locator(".graph-svg .nd[data-ref]").first.wait_for()
        page.evaluate(
            """async () => {
              const { dnd } = await import('@orberad/sdk');
              const source = document.createElement('button');
              source.textContent = 'Outside job';
              source.style.cssText = 'position:fixed;left:80px;bottom:8px;z-index:50';
              source.onpointerdown = (e) => dnd.start('sample-f-job', { id: 'j2' }, e);
              document.body.append(source);
            }"""
        )
        source = page.get_by_role("button", name="Outside job")
        node = page.locator(".graph-svg .nd[data-ref] .core").first
        page.wait_for_function("() => !document.querySelector('.graph-svg .nd:not([transform])')")
        ref = node.evaluate("e => e.closest('[data-ref]').getAttribute('data-ref')")
        drag(page, source, node)
        assert page.evaluate(LAST)["ref"] == ref
        name = page.locator(".graph-svg .circle-name[data-group]:not(.tucked)").first
        drag(page, source, name)
        assert page.evaluate(LAST)["group"] == name.get_attribute("data-group")


@pytest.mark.parametrize("size", SIZES)
def test_a_view_of_the_fleet_opens_agents_beside_itself(size: str) -> None:
    with paired(size, ENTRIES) as page:
        if size == "desktop":
            page.get_by_role("button", name="Views").click()
            page.get_by_role("menuitem", name="City").click()
        else:
            ribbon = page.locator(".ribbon")
            ribbon.get_by_role("button", name="Graph").click()
            expect(page.locator(".graph-svg")).to_be_visible()
            ribbon.get_by_role("button", name="City").click()
        city = page.get_by_role("heading", name="The city")
        expect(city).to_be_visible()
        expect(page.locator(".graph-svg")).to_be_hidden()
        page.get_by_role("button", name="Open from the fleet").click()
        page.wait_for_url(re.compile(r"/app/agents/box1/"))
        expect(page.locator(".chat-head")).to_be_visible()
        if size == "desktop":
            expect(city).to_be_visible()
            page.get_by_role("radio", name="List").click()
            expect(city).to_be_hidden()
        else:
            page.go_back()
            page.locator(".ribbon").get_by_role("button", name="List").click()
            expect(page.locator(".card").first).to_be_visible()


@pytest.mark.parametrize("size", SIZES)
def test_badges_sections_and_a_command_of_a_page(size: str) -> None:
    with paired(size, ENTRIES) as page:
        badge = page.locator(".card .badge-text").first
        expect(badge).to_have_text("a topic with a long name 0")
        assert badge.evaluate("e => e.scrollWidth > e.clientWidth")
        title = page.locator(".card .badge").first.get_attribute("title")
        assert title == "a topic with a long name 0"
        today = page.get_by_role("region", name="Today")
        if size == "desktop":
            today.get_by_role("button", name="Count").click()
            expect(badge).to_have_text("a topic with a long name 1")
        else:
            expect(today).to_have_count(0)

        page.goto(f"{origin(page)}/app/hosts")
        expect(page.locator(".host-tile .badge").first).to_have_text(re.compile(r"^via box"))

        page.goto(f"{origin(page)}/app/groups")
        pins = page.get_by_role("region", name="Pins")
        expect(pins.first).to_contain_text("Pinned in ")
        expect(pins.first).to_be_visible()
        if size == "desktop":
            page.locator("body").press("u")
            expect(page.locator(".toast").filter(has_text="groups page")).to_be_visible()


@pytest.mark.parametrize("size", SIZES)
def test_the_list_opens_what_folds_a_row_away(size: str) -> None:
    with paired(size, ENTRIES) as page:
        if size == "phone":
            # paired() sorts a phone's list by rank; groups are what is folded here
            page.evaluate("localStorage.setItem('orberad.list.mode', '\"group\"')")
        page.evaluate('localStorage.setItem(\'orberad.list.fold\', \'{"m":"collapsed","o":{}}\')')
        page.reload()
        head = page.locator(".sec-head").first
        expect(head).to_have_attribute("aria-expanded", "false")
        expect(page.locator(".card")).to_have_count(0)
        ref = page.evaluate(
            """async () => {
              const { state, events } = await import('@orberad/sdk');
              const cards = Object.values(state.get().fleet.cards);
              const found = cards.find((c) => c.group_id && c.main !== false && c.word !== 'dead');
              events.emit('list.reveal', { ref: 'box1/nobody' });
              events.emit('list.reveal', { ref: found.ref });
              return found.ref;
            }"""
        )
        row = page.locator(f'.card[data-ref="{ref}"]')
        expect(row).to_be_in_viewport()
