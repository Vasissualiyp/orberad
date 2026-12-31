"""The list of agents."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from orberad.testing import browser
from orberad.web.fixture import agent_refs

from .conftest import (
    App,
    by_rank,
    card,
    choose,
    fault,
    get,
    hold_on_a_busy_page,
    long_press,
    menu_item,
    phone_page,
    post,
    sheet,
    step,
    swipe,
    toast,
    wait_idle,
)

STATIC = Path(__file__).parents[2] / "src" / "orberad" / "web" / "static"
# these need the key dispatcher and the filter's fields, not the plain first versions of both
needs_keys = pytest.mark.skipif(
    not (STATIC / "shell" / "keys-logic.js").exists(), reason="no command dispatcher"
)
needs_fields = pytest.mark.skipif(
    not (STATIC / "filter" / "fields.js").exists(), reason="no filter fields"
)


def shown_refs(page) -> list[str]:
    return page.locator(".card").evaluate_all("n => n.map(e => e.dataset.ref)")


def menu_of(page, ref: str, label: str) -> None:
    card(page, ref).click(button="right")
    menu_item(page, label).click()


PLUGIN = """
from pathlib import Path
from typing import Any

from orberad.kernel.contrib import AssetBundle


class Plugin:
    id = "badger"
    owner = "badger"
    requires = ()
    optional = ()

    def register(self, api):
        directory = str(Path(__file__).parent / "static")
        api.points.contribute("core.assets", AssetBundle("badger", directory, ("page.js",), "app"))


CONTRIBUTOR = Plugin()
"""
SCRIPT = """
export function register(sdk) {
  sdk.points.contribute('core.badges', {
    id: 'badger',
    place: 'card',
    render: () => ({ glyph: '*', text: 'B', tone: 'info' }),
  });
  sdk.points.contribute('core.pages', {
    id: 'badger',
    title: 'Badger',
    icon: 'info',
    route: '/app/x/badger',
    section: 'more',
    load: () => new Promise((resolve) => {
      window.finishLoading = () => resolve((el) => {
        el.textContent = 'the badger page';
        return { update() {}, focus() {}, destroy() {} };
      });
    }),
  });
}
"""


@pytest.mark.parametrize("engine", ["chromium", "firefox", "webkit"])
def test_cards_follow_the_servers_rank_and_say_their_state(app: App, engine: str) -> None:
    with app.page(engine) as (page, _):
        fleet = get(page, "/api/fleet")
        wanted = [c["ref"] for c in fleet["cards"] if c["word"] != "dead"]
        cards = page.locator(".card")
        expect(page.locator(".sec-head").first).to_be_visible()
        by_rank(page)
        expect(cards).to_have_count(len(wanted))
        assert cards.evaluate_all("n => n.map(e => e.dataset.ref)") == wanted
        by_word = {c["word"]: c["ref"] for c in fleet["cards"]}
        for word, label, shape in (
            ("needs_permission", "Needs permission", "square"),
            ("waiting_input", "Waiting for you", "diamond"),
            ("error", "Error", "triangle"),
            ("limited", "Limited", "clock"),
            ("working", "Working", "dot"),
            ("background", "Background work", "ring"),
        ):
            row = card(page, by_word[word])
            expect(row.locator(".word")).to_have_text(label)
            expect(row.locator(".dot")).to_have_attribute("data-shape", shape)
            assert label in (row.get_attribute("aria-label") or "")


def test_keys_move_the_selection_and_open(app: App) -> None:
    with app.page() as (page, _):
        cards = page.locator(".card")
        cards.first.wait_for()
        by_rank(page)
        page.locator(".list h1").click()
        first, second = (cards.nth(i).get_attribute("data-ref") for i in (0, 1))
        page.keyboard.press("j")
        expect(cards.nth(0)).to_be_focused()
        page.keyboard.press("j")
        expect(cards.nth(1)).to_be_focused()
        page.keyboard.press("k")
        expect(cards.nth(0)).to_be_focused()
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        page.wait_for_url(re.compile(re.escape(second) + "$"))
        expect(card(page, second)).to_have_attribute("aria-current", "page")
        expect(card(page, first)).not_to_have_attribute("aria-current", "page")


def test_ended_agents_are_hidden_until_asked_for(app: App) -> None:
    with app.page() as (page, _):
        dead = card(page, agent_refs()["dead"])
        page.locator(".card").first.wait_for()
        by_rank(page)
        expect(dead).to_have_count(0)
        page.get_by_label("Show ended").check()
        expect(dead).to_be_visible()
        expect(dead.locator(".word")).to_have_text("Ended")
        page.get_by_label("Show ended").uncheck()
        expect(dead).to_have_count(0)


def test_an_empty_fleet_shows_how_to_start_one(app: App) -> None:
    with app.page() as (page, _):
        post(page, "/api/x/fixture/reset", {"seed": -1})
        expect(page.locator(".empty")).to_contain_text("No agents yet.")
        page.reload()
        expect(page.locator(".empty")).to_contain_text("No agents yet.")
        page.locator(".empty").get_by_role("button", name="New agent").click()
        page.wait_for_url(re.compile(r"/app/new$"))


def test_a_fleet_that_cannot_be_loaded_offers_to_retry(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"500|ERR_FAILED|Failed to load")
        page.route("**/api/fleet*", lambda route: route.fulfill(status=500, body="{}"))
        # without the first payload in the page, the list asks for itself
        page.route("**/app/agents", _without_boot_fleet)
        page.route("**/api/events*", lambda route: route.abort())
        page.reload()
        expect(page.locator(".empty")).to_contain_text("Could not load agents.")
        page.unroute("**/api/fleet*")
        page.get_by_role("button", name="Retry", exact=True).click()
        page.locator(".card").first.wait_for()


def _without_boot_fleet(route) -> None:
    answer = route.fetch()
    body = re.sub(r'"fleet":.*?,"plugins"', '"fleet":null,"plugins"', answer.text(), flags=re.S)
    route.fulfill(response=answer, body=body)


def test_kill_asks_for_the_name_of_an_agent_at_work(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"409|Failed to load")
        refs = agent_refs()
        working = card(page, refs["stream"])
        by_rank(page)
        menu_of(page, refs["stream"], "Kill agent…")
        kill = sheet(page).get_by_role("button", name="Kill agent")
        expect(sheet(page)).to_contain_text("Working")
        expect(kill).to_be_disabled()
        sid = working.get_attribute("aria-label")
        assert sid
        box = sheet(page).locator("input")
        box.fill("nobody")
        expect(kill).to_be_disabled()
        fault(page, "act", "stale")
        wanted = next(c for c in get(page, "/api/fleet")["cards"] if c["ref"] == refs["stream"])
        box.fill(f" {wanted['sid'].upper()} ")
        expect(kill).to_be_enabled()
        box.press("Enter")
        expect(toast(page, "ended")).to_be_visible()
        expect(working).to_have_count(0)
        # an agent that is done needs no typing, and Escape keeps it
        menu_of(page, refs["marked"], "Kill agent…")
        expect(sheet(page)).to_contain_text("Done")  # the sheet is there, and asks for no typing
        expect(sheet(page).locator("input")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(sheet(page)).to_have_count(0)
        expect(card(page, refs["marked"])).to_be_visible()


def test_an_escape_before_the_sheet_comes_means_no_sheet(app: App) -> None:
    with app.page() as (page, _):
        held: list[Any] = []

        def hold(route: Any) -> None:  # a slow network: the sheet's code comes after the Escape
            held.append(route)

        page.route("**/actions/sheets.js", hold)
        page.reload()
        by_rank(page)
        menu_of(page, agent_refs()["marked"], "Kill agent…")
        page.keyboard.press("Escape")
        assert held, "the sheet's code is asked for at the click"
        held[0].continue_()
        # the page's own wait for the module ends before this one, which then lets a task pass
        script = "(url) => import(url).then(() => new Promise((r) => setTimeout(r)))"
        page.evaluate(script, held[0].request.url)
        assert sheet(page).count() == 0


def test_ended_agents_can_be_revived_and_deleted(app: App) -> None:
    with app.page() as (page, _):
        dead = card(page, agent_refs()["dead"])
        by_rank(page)
        page.get_by_label("Show ended").check()
        dead.click(button="right")
        expect(menu_item(page, "Kill agent…")).to_have_count(0)
        menu_item(page, "Delete…").click()
        page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
        page.get_by_role("button", name="Delete 1 ended…").click()
        expect(sheet(page)).to_contain_text("1 will be deleted, 0 kept")
        page.keyboard.press("Escape")
        menu_of(page, agent_refs()["dead"], "Revive…")
        page.get_by_role("dialog").get_by_role("button", name="Revive").click()
        revived = toast(page, "Revived")
        expect(revived.get_by_role("button", name="Open")).to_be_visible()
        expect(dead.locator(".word")).not_to_have_text("Ended")


def test_marks_rename_and_the_selection(app: App) -> None:
    with app.page() as (page, _):
        refs = agent_refs()
        done = card(page, refs["background"])
        menu_of(page, refs["background"], "Mark done")
        expect(done.locator(".badge").filter(has_text="done")).to_be_visible()
        toast(page, "Marked done").get_by_role("button", name="Undo").click()
        expect(done.locator(".badge").filter(has_text="done")).to_have_count(0)
        menu_of(page, refs["background"], "Rename…")
        sheet(page).get_by_label("Label").fill("release notes")
        sheet(page).get_by_role("button", name="Save").click()
        expect(done.locator(".card-title")).to_have_text("release notes")
        by_rank(page)
        page.get_by_role("button", name="Select", exact=True).click()
        order = shown_refs(page)
        card(page, order[0]).click()
        card(page, order[2]).click(modifiers=["Shift"])
        expect(page.locator(".bulk-count")).to_have_text("3 selected")
        assert page.url.endswith("/app/agents"), "a card does not open while selecting"
        card(page, order[0]).click()
        card(page, order[1]).click()
        card(page, order[2]).click()
        card(page, refs["unseen"]).click()
        card(page, refs["stream"]).click()
        done = card(page, refs["unseen"])
        page.locator(".bulkbar").get_by_role("button", name="Dismiss").click()
        expect(toast(page, "Dismiss: done for 1, skipped 1")).to_be_visible()
        expect(done).to_have_count(0)
        expect(page.locator(".bulk-count")).to_have_text("1 selected")
        expect(page.get_by_role("button", name="1 dismissed")).to_be_visible()
        page.locator(".bulkbar").get_by_role("button", name="Cancel").click()
        expect(page.locator(".bulkbar")).to_be_hidden()
        expect(page.locator(".card-pick")).to_have_count(0)


@needs_fields
def test_dismissed_agents_are_found_and_restored(app: App) -> None:
    with app.page() as (page, _):
        ref = agent_refs()["unseen"]
        menu_of(page, ref, "Dismiss")
        expect(card(page, ref)).to_have_count(0)
        page.get_by_role("button", name="1 dismissed").click()
        expect(page.locator(".card")).to_have_count(1)
        menu_of(page, ref, "Restore")
        expect(toast(page, "Restored")).to_be_visible()


def test_subagents_nest_under_their_parent(app: App) -> None:
    with app.page() as (page, _):
        refs = agent_refs()
        page.get_by_role("button", name="+2 hidden").click()
        kids = page.get_by_role("button", name="2 sub")
        expect(card(page, refs["subagent"])).to_have_count(0)
        kids.click()
        expect(card(page, refs["subagent"])).to_have_class(re.compile("nested"))
        expect(card(page, refs["subagent2"])).to_be_visible()
        order = shown_refs(page)
        at = order.index(refs["parent"])
        assert set(order[at + 1 : at + 3]) == {refs["subagent"], refs["subagent2"]}
        assert page.evaluate("() => localStorage['orberad.list.kids']") == f'["{refs["parent"]}"]'


def test_sections_fold_and_the_choice_is_kept(app: App) -> None:
    with app.page() as (page, _):
        heads = page.locator(".sec-head")
        expect(heads).to_have_count(3)
        assert heads.locator(".sec-name").all_text_contents() == [
            "demo-project",
            "docs",
            "Ungrouped",
        ]
        everyone = page.locator(".card").count()
        heads.first.click()
        expect(heads.first).to_have_attribute("aria-expanded", "false")
        assert page.locator(".card").count() < everyone
        choose(page, "Sections", "All sections closed")
        expect(page.locator(".card")).to_have_count(0)
        page.reload()
        expect(heads.first).to_have_attribute("aria-expanded", "false")
        choose(page, "Sections", "Sections with something going on open")
        expect(page.locator(".list-rest").first).to_contain_text("asleep")


def test_the_reader_stays_put_while_states_change(app: App) -> None:
    with app.page(size={"viewport": {"width": 1280, "height": 600}}) as (page, _):
        page.locator(".card").first.wait_for()
        by_rank(page)
        scroller = page.locator(".list .scroll")
        scroller.evaluate("e => (e.scrollTop = 260)")
        first = """() => {
          const scroller = document.querySelector('.list .scroll');
          const edge = scroller.getBoundingClientRect().top;
          const row = [...scroller.querySelectorAll('.card-row')]
            .find((el) => el.getBoundingClientRect().bottom > edge);
          window.__first ??= row;
          return [window.__first.getBoundingClientRect().top - edge, window.__first.isConnected];
        }"""
        before = page.evaluate(first)
        refs = agent_refs()
        for purpose in ("unseen", "background"):
            post(page, "/api/agents/" + refs[purpose] + "/pin", {"pinned": True})
        step(page, 5, 1)
        wait_idle(page)
        expect(page.locator(".card").first).to_have_attribute(
            "data-ref", re.compile("|".join(map(re.escape, refs.values())))
        )
        after = page.evaluate(first)
        assert after[1] and abs(after[0] - before[0]) <= 1, (before, after)


@needs_keys
def test_keys_mark_select_and_fold(app: App) -> None:
    with app.page() as (page, _):
        page.locator(".card").first.wait_for()
        by_rank(page)
        page.locator(".list h1").click()
        order = shown_refs(page)
        page.keyboard.press("j")
        page.keyboard.press("j")
        page.keyboard.press("j")
        expect(card(page, order[2])).to_be_focused()
        page.keyboard.press("x")
        expect(card(page, order[2]).locator(".badge").filter(has_text="done")).to_be_visible()
        toast(page, "Marked done").get_by_role("button", name="Undo").click()
        expect(card(page, order[2]).locator(".badge").filter(has_text="done")).to_have_count(0)
        card(page, order[0]).focus()
        page.keyboard.press("v")
        page.keyboard.press("Space")
        page.keyboard.press("j")
        page.keyboard.press("Space")
        expect(page.locator(".bulk-count")).to_have_text("2 selected")
        page.keyboard.press("Escape")
        expect(page.locator(".bulkbar")).to_be_hidden()
        page.keyboard.press("w")
        expect(page.locator(".sec-head")).to_have_count(3)
        card(page, shown_refs(page)[0]).focus()
        page.keyboard.press("z")
        expect(page.locator(".sec-head").first).to_have_attribute("aria-expanded", "false")
        # active, the default, then open, then closed
        page.keyboard.press("Shift+Z")
        expect(page.locator('.sec-head[aria-expanded="false"]')).to_have_count(0)
        page.keyboard.press("Shift+Z")
        expect(page.locator(".card")).to_have_count(0)


def test_a_phone_swipes_holds_and_pulls(app: App) -> None:
    with phone_page(app) as (page, _):
        refs = agent_refs()
        by_rank(page, tap=True)
        target = card(page, refs["unseen"])
        target.scroll_into_view_if_needed()
        address = page.url
        swipe(page, target, 0, -120)
        expect(toast(page)).to_have_count(0)
        target.scroll_into_view_if_needed()
        swipe(page, target, 220)
        expect(toast(page, "Marked done")).to_be_visible()
        expect(target.locator(".badge").filter(has_text="done")).to_be_visible()
        other = card(page, refs["background"])
        other.scroll_into_view_if_needed()
        swipe(page, other, -130)
        tray = page.locator(".tray")
        expect(tray.get_by_role("button", name="Move")).to_be_enabled()
        expect(tray.get_by_role("button", name="Idle")).to_be_enabled()
        expect(tray.get_by_role("button", name="Open")).to_be_visible()
        card(page, refs["stream"]).tap(force=True)
        expect(tray).to_have_count(0)
        long_press(page, other)
        expect(sheet(page).get_by_role("menuitem", name="Kill agent…")).to_be_visible()
        assert page.url == address, "neither the hold nor the tap opened an agent"
        page.keyboard.press("Escape")
        expect(sheet(page)).to_have_count(0)
        # the hold is over: the next taps click again, also where no card starts a new hold
        page.get_by_role("button", name="Select", exact=True).tap()
        other.tap()
        expect(page.locator(".bulk-count")).to_have_text("1 selected")
        page.get_by_role("button", name="Cancel").tap()
        asked: list[str] = []
        page.on("request", lambda r: asked.append(r.url) if "/api/fleet" in r.url else None)
        page.locator(".list .scroll").evaluate("e => (e.scrollTop = 0)")
        # the toast of the swipe covers the first card
        row = page.locator(".card").nth(1)
        swipe(page, row, 0, 200)
        wait_idle(page)
        swipe(page, row, 0, 200)
        wait_idle(page)
        assert len(asked) == 1, asked


def test_a_hold_opens_the_menu_on_a_busy_page_too_and_a_tap_does_not(app: App) -> None:
    """The page hears late of the finger: what counts is how long the finger was down."""
    with phone_page(app) as (page, _):
        by_rank(page, tap=True)
        row = card(page, agent_refs()["background"])
        row.scroll_into_view_if_needed()
        address = page.url
        hold_on_a_busy_page(page, row, busy_ms=300, held_ms=650)
        expect(sheet(page).get_by_role("menuitem", name="Kill agent…")).to_be_visible()
        assert page.url == address, "the hold did not open the agent"
        page.keyboard.press("Escape")
        expect(sheet(page)).to_have_count(0)
        hold_on_a_busy_page(page, row, busy_ms=300, held_ms=350)
        page.wait_for_url(lambda url: url != address)
        expect(sheet(page)).to_have_count(0)


def test_a_tap_whose_end_the_busy_page_hears_late_is_no_hold(app: App) -> None:
    with phone_page(app) as (page, _):
        by_rank(page, tap=True)
        row = card(page, agent_refs()["background"])
        row.scroll_into_view_if_needed()
        address = page.url
        hold_on_a_busy_page(page, row, busy_ms=900, held_ms=300, busy_first=False)
        page.wait_for_url(lambda url: url != address)
        expect(sheet(page)).to_have_count(0)


def test_the_finger_that_opened_the_menu_chooses_nothing_from_it(app: App) -> None:
    """The menu can lie under the finger, and a click of its own may still come."""
    with phone_page(app) as (page, _):
        by_rank(page, tap=True)
        row = card(page, agent_refs()["background"])
        row.scroll_into_view_if_needed()
        asked = []
        page.on("request", lambda r: asked.append(r.url) if r.method == "POST" else None)
        hold_on_a_busy_page(page, row, busy_ms=300, held_ms=650)
        kill = menu_item(page, "Kill agent…")
        expect(kill).to_be_visible()
        kill.evaluate("e => e.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 1}))")
        expect(kill).to_be_visible()
        assert asked == []
        kill.tap()  # a finger that comes down on it does choose
        expect(kill).to_have_count(0)


@pytest.mark.parametrize("second", ["on the list", "beside it"])
def test_two_fingers_hold_nothing(app: App, second: str) -> None:
    with phone_page(app) as (page, _):
        by_rank(page, tap=True)
        row = card(page, agent_refs()["background"])
        row.scroll_into_view_if_needed()
        address = page.url
        box = row.bounding_box()
        beside = page.locator(".ribbon").bounding_box()
        other = (box["x"] + 160, box["y"] + 20)
        if second == "beside it":
            other = (beside["x"] + 2, beside["y"] + 2)
        fingers = [
            {"x": box["x"] + 60, "y": box["y"] + 10, "id": 0},
            {"x": other[0], "y": other[1], "id": 1},
        ]
        session = page.context.new_cdp_session(page)
        for kind, down in (("touchStart", fingers[:1]), ("touchStart", fingers)):
            session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": down})
        page.evaluate("() => new Promise(done => setTimeout(done, 700))")
        session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.evaluate("() => new Promise(done => setTimeout(done, 100))")
        expect(sheet(page)).to_have_count(0)
        assert page.url == address


class TestPlugin:
    @pytest.fixture
    def app_env(self, tmp_path: Path) -> dict[str, str]:
        package = tmp_path / "plugin" / "badger_plugin"
        (package / "static").mkdir(parents=True)
        (package / "__init__.py").write_text(PLUGIN)
        (package / "static" / "page.js").write_text(SCRIPT)
        return {
            "PYTHONPATH": os.pathsep.join(
                filter(None, [str(package.parent), os.environ.get("PYTHONPATH")])
            ),
            "ORBERAD_CONTRIB": "badger_plugin:CONTRIBUTOR",
        }

    def test_the_badges_of_a_plugin_are_on_the_cards(self, app: App) -> None:
        with app.page() as (page, _):
            badge = page.locator(".card .badge").filter(has_text="B").first
            expect(badge).to_have_text("*B")
            expect(badge).to_be_visible()

    def test_a_page_that_loads_late_does_not_cover_the_one_opened_since(self, app: App) -> None:
        with app.page() as (page, _):
            page.locator('.rail [data-page="badger"]').click()
            expect(page.locator(".card").first).to_be_hidden()
            page.locator('.rail [data-page="agents"]').click()
            expect(page.locator(".card").first).to_be_visible()
            page.evaluate("() => window.finishLoading()")
            expect(page.get_by_text("the badger page")).to_have_count(1)
            expect(page.get_by_text("the badger page")).to_be_hidden()
            expect(page.locator(".card").first).to_be_visible()
            assert page.title().startswith("Agents")


def test_the_age_stays_at_the_right_edge_beside_a_wide_badge(app: App) -> None:
    with app.page() as (page, _):
        page.locator(".card").first.wait_for()
        edges = page.evaluate("""() => {
          const card = document.querySelector('.card');
          const badges = card.querySelector('.badges');
          badges.hidden = false;
          badges.textContent = 'a wide badge '.repeat(3);
          const box = (name) => card.querySelector(name).getBoundingClientRect();
          const inner = card.getBoundingClientRect().right
            - parseFloat(getComputedStyle(card).paddingRight);
          return [inner, box('.card-age').right, box('.badges').right, box('.card-age').left];
        }""")
        inner, age_right, badges_right, age_left = edges
        assert abs(inner - age_right) < 1 and badges_right <= age_left


# every badge is drawn whole or not at all, and the menu button lies over none
_CHIPS = """(row) => {
  const list = row.querySelector('.badges');
  const menu = row.querySelector(':scope > .qa');
  const shut = !menu || getComputedStyle(menu).display === 'none' || menu.matches('[hidden]')
    || getComputedStyle(menu).opacity === '0';
  const box = list.getBoundingClientRect();
  return [...list.children].map((chip) => {
    const at = chip.getBoundingClientRect();
    const words = chip.querySelector('.badge-text');
    const over = !shut && ((b) => at.left < b.right && b.left < at.right
      && at.top < b.bottom && b.top < at.bottom)(menu.getBoundingClientRect());
    const shown = at.top < box.bottom - 1 && at.width > 0;
    return {
      text: chip.textContent,
      shown,
      cut: shown && (chip.scrollWidth > chip.clientWidth || at.right > box.right + 0.5
        || Boolean(words && words.scrollWidth > words.clientWidth)),
      covered: shown && over,
    };
  });
}"""


@pytest.mark.parametrize("size", [browser.DESKTOP, browser.PHONE], ids=["desktop", "phone"])
def test_the_draft_chip_is_whole_or_gone(app: App, size) -> None:
    with app.page(size=size) as (page, _):
        page.locator(".card").first.wait_for()
        ref = shown_refs(page)[0]
        page.evaluate(
            "ref => localStorage.setItem('orberad.drafts',"
            " JSON.stringify({[ref]: {t: 'half a thought', at: Date.now()}}))",
            ref,
        )
        page.reload()
        target = card(page, ref)
        draft = target.locator(".badge").filter(has_text="draft")
        expect(draft).to_have_count(1)
        row = page.locator(".card-row").filter(has=target)

        def check() -> list[dict[str, Any]]:
            found = row.evaluate(_CHIPS)
            assert [c for c in found if c["cut"] or c["covered"]] == []
            return found

        def look() -> list[dict[str, Any]]:
            if size == browser.PHONE:
                return check()
            page.mouse.move(0, 0)
            check()
            target.hover()
            check()
            page.mouse.move(0, 0)
            target.focus()
            return check()

        # beside its title alone there is room for it
        assert [c["shown"] for c in look() if c["text"] == "draft"] == [True]
        # with what else a row may carry, and a long title
        row.evaluate("""(row) => {
          row.querySelector('.card-title').textContent = 'Move the importer to the new queue';
          const list = row.querySelector('.badges');
          const draft = [...list.children].find((c) => c.textContent === 'draft');
          for (const [words, before] of [['in progress', draft], ['review wanted', null]]) {
            const chip = draft.cloneNode(true);
            chip.querySelector('.badge-text').textContent = words;
            list.insertBefore(chip, before);
          }
        }""")
        look()
