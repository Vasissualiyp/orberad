"""The timeline and an agent's History tab: ranges, zoom and drag, keys and sections, opening a
conversation from a mark, the phone's Feed, narrow panes and the real server."""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from playwright.sync_api import expect

from agentctl_core.auth.pairing import Pairing
from agentctl_core.testing import browser, web
from agentctl_core.web.cmd import new_pairing
from agentctl_core.web.fixture import agent_refs

from .conftest import App, _served, get, post, sheet, toast, touch_drag, wait_idle
from .test_login import host_paths
from .test_real import _say, agent  # noqa: F401 - the fixture of a real, fake-harness agent

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:
    """One fixture server for the tests of this file, which change nothing that lasts."""
    home = tmp_path_factory.mktemp("timeline") / "actl"
    with _served({"ACTL_HOME": str(home), "ACTL_HOST_NAME": "box1"}) as served:
        yield served


def _open(app: App, **more: Any) -> Any:
    code = new_pairing(Pairing(host_paths(app)), app.url.rstrip("/"), name="", role="owner")
    return app.page(link=code["link"], **more)


def _data(page: Any, name: str) -> str:
    return page.locator(".tl").get_attribute(f"data-{name}") or ""


def _num(page: Any, name: str) -> float:
    return float(_data(page, name) or 0)


def _until(page: Any, expression: str) -> None:
    page.wait_for_function(f"() => {expression}")


def _ready(page: Any, app: App) -> None:
    page.goto(f"{app.url}app/timeline")
    page.locator(".tl-lab.lane").first.wait_for()
    wait_idle(page)


def _mark(page: Any, nth: int = 1) -> tuple[str, dict[str, float]]:
    """A lane and a place on the canvas of one of its marks."""
    ref = page.locator(".tl-lab.lane").nth(nth).get_attribute("data-ref")
    point = page.evaluate(
        """(ref) => { const t = document.querySelector('.tl').__tl;
          const marks = t.lane(ref).mk.filter((m) => m[1] === 'agent.message');
          const all = marks.length ? marks : t.lane(ref).mk;
          return t.pointOf(ref, all[all.length >> 1][0]); }""",
        ref,
    )
    return str(ref), point


_INK = """() => { const c = document.querySelector('.tl-cv'), k = c.height / c.clientHeight;
  const d = c.getContext('2d').getImageData(0, 30 * k, c.width, 120 * k).data;
  let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 40) n++; return n; }"""


def test_the_chord_opens_it_the_ranges_change_and_still_motion_draws_once(shared: App) -> None:
    with _open(shared) as (page, _):
        page.emulate_media(reduced_motion="reduce")
        page.keyboard.press("g")
        page.keyboard.press("t")
        page.wait_for_url(re.compile(r"/app/timeline"))
        page.locator(".tl-lab.lane").first.wait_for()
        for label, seconds in (("1h", 3600), ("7d", 604800), ("30d", 2592000), ("24h", 86400)):
            button = page.locator(f'.tl-head [data-r="{label}"]')
            button.click()
            _until(page, f"+document.querySelector('.tl').dataset.span === {seconds}")
            _until(
                page,
                "(() => { const d = document.querySelector('.tl').dataset;"
                f" return d.until - d.since === {seconds}; }})()",
            )
            expect(button).to_have_attribute("aria-pressed", "true")
        page.locator('.tl-head [data-r="1h"]').click()
        _until(page, "document.querySelector('.tl').dataset.res === '10'")  # finer data was asked
        wait_idle(page)
        page.evaluate("document.querySelector('.tl').__tl.probe(true)")
        page.wait_for_timeout(1000)
        assert len(page.evaluate("document.querySelector('.tl').__tl.probe(false)")) <= 2

        canvas = page.locator(".tl-cv")
        expect(canvas).to_have_attribute("role", "img")
        expect(canvas).to_have_attribute("aria-label", re.compile(r"^Timeline\. \d+ agents"))
        expect(page.locator(".tl-sr")).to_have_attribute("aria-live", "polite")


def test_the_wheel_zooms_without_a_blank_frame_and_a_drag_pans(shared: App) -> None:
    with _open(shared) as (page, _):
        _ready(page, shared)
        box = page.locator(".tl-cv").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.7, box["y"] + 80)
        span, res = _num(page, "span"), _data(page, "res")
        held: list[Any] = []  # the server is slow: what it is asked for waits

        def hold(route: Any) -> None:
            held.append(route)

        page.route("**/api/history/lanes*", hold)
        blank = 0
        for _ in range(14):
            page.mouse.wheel(0, -240)
            blank += page.evaluate(_INK) < 200
            page.wait_for_timeout(30)
        page.wait_for_timeout(400)
        assert held and page.evaluate(_INK) >= 200
        assert blank == 0, "the canvas blanked while zooming"
        while held:
            held.pop().continue_()
        page.unroute("**/api/history/lanes*", hold)
        _until(page, f"document.querySelector('.tl').dataset.res !== '{res}'")
        assert 300 <= _num(page, "span") < span / 4
        assert _data(page, "follow") == "0"
        page.locator(".tl-now").click()
        _until(page, "document.querySelector('.tl').dataset.follow === '1'")

        page.locator('.tl-head [data-r="24h"]').click()
        wait_idle(page)
        since = _num(page, "since")
        page.mouse.move(box["x"] + 300, box["y"] + 150)
        page.mouse.down()
        page.mouse.move(box["x"] + 500, box["y"] + 150, steps=6)
        page.mouse.up()
        assert _num(page, "since") < since - 3000  # dragged to the right is earlier
        assert _data(page, "follow") == "0"
        page.keyboard.press("t")
        _until(page, f"+document.querySelector('.tl').dataset.since >= {since - 2}")


def test_sections_fold_and_the_keys_move_among_the_lanes(shared: App) -> None:
    with _open(shared) as (page, _):
        _ready(page, shared)
        heads = page.locator(".tl-lab.sec")
        expect(heads.filter(has_text="Ungrouped")).to_have_count(1)
        lanes = page.locator(".tl-lab.lane")
        before = lanes.count()
        heads.first.click()
        _until(page, f"document.querySelectorAll('.tl-lab.lane').length < {before}")
        expect(heads.first).to_have_attribute("aria-expanded", "false")
        heads.first.click()
        _until(page, f"document.querySelectorAll('.tl-lab.lane').length === {before}")

        keys = page.keyboard
        current = page.locator(".tl-lab[aria-selected=true]")
        page.locator(".tl").focus()
        keys.press("j")
        keys.press("j")
        expect(current).to_have_count(1)
        first = current.get_attribute("data-ref") or current.get_attribute("data-sec")
        keys.press("j")
        keys.press("k")
        assert (current.get_attribute("data-ref") or current.get_attribute("data-sec")) == first
        keys.press("l")
        expect(page.locator(".tl-panel")).to_be_visible()
        expect(page.locator(".tl-sr")).not_to_have_text("")
        keys.press("Escape")
        expect(page.locator(".tl-panel")).to_be_hidden()
        keys.press("Enter")
        expect(page.locator(".tl-panel")).to_be_visible()
        keys.press("Escape")
        keys.press("1")  # digits answer prompts elsewhere; nothing here takes them
        expect(page.locator(".tl-panel")).to_be_hidden()
        span = _num(page, "span")
        keys.press("+")
        _until(page, f"+document.querySelector('.tl').dataset.span < {span}")
        keys.press("-")
        keys.press("-")
        _until(page, f"+document.querySelector('.tl').dataset.span > {span}")
        keys.press("/")
        expect(page.locator(".tl-text")).to_be_focused()
        keys.type("release checklist")
        _until(page, "document.querySelectorAll('.tl-lab.lane').length === 1")
        page.locator(".tl-text").fill("")

        scope = page.locator(".tl-scope")
        group = scope.locator("option").nth(1).get_attribute("value")
        scope.select_option(group)
        _until(page, "document.querySelectorAll('.tl-lab.sec').length === 0")
        expect(lanes.first).to_be_visible()


def test_a_mark_lists_its_events_and_opens_the_conversation(shared: App) -> None:
    with _open(shared) as (page, _):
        _ready(page, shared)
        ref, point = _mark(page)
        page.mouse.click(point["x"], point["mk"])
        panel = page.locator(".tl-panel")
        expect(panel.locator(".tl-open-at")).to_be_visible()
        expect(panel.locator(".tl-evs li").first).to_have_text(re.compile(r"\S"))
        panel.locator(".tl-open-at").click()
        page.wait_for_url(re.compile(r"/app/agents/" + re.escape(ref)))
        # at a turn, or told that the time is older than what the conversation keeps
        landed = page.locator(".turns [data-turn], .toast").first
        expect(landed).to_be_visible()

        _ready(page, shared)
        page.locator('.tl-head [data-r="24h"]').click()  # marks one apart, as the day shows them
        _until(page, "+document.querySelector('.tl').dataset.span === 86400")
        wait_idle(page)
        ref, point = _mark(page, 2)
        page.mouse.dblclick(point["x"], point["mk"])
        page.wait_for_url(re.compile(r"/app/agents/" + re.escape(ref)))

        page.get_by_role("tab", name="History").click()
        strip = page.locator(".phist .tl-strip")
        expect(strip).to_be_visible()
        expect(page.locator(".phist .tl-hsum")).to_contain_text("sent")
        row = page.locator(".phist .tl-frb").first
        row.click()
        expect(page.locator(".chat .turns")).to_be_visible()


def test_the_phone_starts_on_the_feed_and_pans_the_lanes(shared: App) -> None:
    with _open(shared, size=browser.PHONE) as (page, _):
        page.goto(f"{shared.url}app/timeline")
        rows = page.locator(".tl-fr")
        rows.first.wait_for()
        expect(page.locator('.tl-tabs [data-t="feed"]')).to_have_attribute("aria-pressed", "true")
        expect(page.locator(".tl-day").first).to_contain_text("Today")
        count = rows.count()
        page.evaluate("document.querySelector('.tl-feed').scrollTop = 1e7")
        _until(page, f"document.querySelectorAll('.tl-fr').length > {count}")
        page.evaluate("document.querySelector('.tl-feed').scrollTop = 0")
        page.locator(".tl-frb").first.tap()
        expect(page.locator(".sheet.tl-sheet .tl-open-at")).to_be_visible()
        page.keyboard.press("Escape")
        page.locator(".tl-sid").first.tap()
        _until(page, "document.querySelector('.tl-text').value.length > 0")
        expect(rows.first).to_be_visible()

        page.locator('.tl-tabs [data-t="lanes"]').tap()
        _until(page, "+document.querySelector('.tl').dataset.rows > 0")
        wait_idle(page)
        since = _num(page, "since")
        box = page.locator(".tl-cv").bounding_box()
        y = box["y"] + box["height"] / 2
        touch_drag(page, (box["x"] + 80, y), (box["x"] + 280, y))
        _until(page, f"+document.querySelector('.tl').dataset.since < {since - 3000}")


def test_narrow_panes_keep_their_own_range_and_folds(shared: App) -> None:
    def pane(number: int, **state: Any) -> dict[str, Any]:
        return {"type": "panel", "id": f"p-tline{number}", "panel": "timeline", "state": state}

    root = {
        "type": "split",
        "dir": "h",
        "ratio": 0.18,
        "a": pane(1, span=3600),
        "b": pane(2),
    }
    with _open(shared) as (page, _):
        post(page, "/api/workspaces/w-timeline", {"name": "Times", "root": root, "expect_rev": 0})
        page.goto(f"{shared.url}app/workspaces/w-timeline")
        narrow, wide = (page.locator(f'[data-pid="p-tline{n}"] .tl') for n in (1, 2))
        expect(narrow).to_have_attribute("data-span", "3600")
        # nobody chose the wide pane's range: it holds the fixture's two days of history
        expect(wide).to_have_attribute("data-span", "604800")
        assert narrow.bounding_box()["width"] < 260
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        narrow.locator('[data-r="7d"]').click()
        wide.locator(".tl-lab.sec").first.click()
        expect(narrow).to_have_attribute("data-span", "604800")
        expect(wide).to_have_attribute("data-span", "604800")
        page.wait_for_timeout(1500)  # the workspace saves what each pane was set to
        page.reload()
        expect(narrow).to_have_attribute("data-span", "604800")
        expect(wide.locator(".tl-lab.sec").first).to_have_attribute("aria-expanded", "false")


# every range the timeline showed, from its first paint on
_SPANS = """window.__spans = [];
new MutationObserver(() => {
  const tl = document.querySelector('.tl');
  if (!tl || tl.style.visibility === 'hidden' || !tl.dataset.span) return;
  if (window.__spans.at(-1) !== tl.dataset.span) window.__spans.push(tl.dataset.span);
}).observe(document, { subtree: true, childList: true, attributes: true });"""


def young(page: Any, age: float) -> None:
    """The fixture's history as if it had begun `age` seconds ago."""
    since: list[float] = []

    def lanes(route: Any) -> None:
        answer = route.fetch().json()
        if not since:  # the first window ends a minute after now
            since.append(answer["end"] - 60 - age)
        cut = since[0] - answer["start"]
        for lane in answer["lanes"]:
            segs = [(max(a, cut), a + d, w) for a, d, w in lane["segs"] if a + d > cut]
            lane["segs"] = [[a, end - a, w] for a, end, w in segs]
            lane["marks"] = [m for m in lane["marks"] if m[0] >= cut]
        answer["lanes"] = [lane for lane in answer["lanes"] if lane["segs"] or lane["marks"]]
        answer["since"] = since[0]
        route.fulfill(json=answer)

    def events(route: Any) -> None:
        answer = route.fetch().json()
        if since:
            given = answer["events"]
            kept = [e for e in given if datetime.fromisoformat(e["ts"]).timestamp() >= since[0]]
            answer["events"], answer["more"] = kept, answer["more"] and len(kept) == len(given)
        route.fulfill(json=answer)

    page.route("**/api/history/lanes*", lanes)
    page.route(re.compile(r".*/api/history\?.*"), events)


@pytest.mark.parametrize(
    ("age", "span"), [(300, "3600"), (3 * 3600, "86400"), (3 * 86400, "604800")]
)
def test_a_young_history_opens_on_the_smallest_range_that_holds_it(
    app: App, age: float, span: str
) -> None:
    with _open(app) as (page, _):
        page.add_init_script(_SPANS)
        young(page, age)
        page.goto(f"{app.url}app/timeline")
        expect(page.locator(".tl")).to_have_attribute("data-span", span)
        page.wait_for_timeout(800)
        assert page.evaluate("window.__spans") == [span]  # decided before the first paint
        # a range the person chose stays, also after a reload
        page.locator('.tl-head [data-r="30d"]').click()
        page.wait_for_timeout(800)  # it settles, then it is kept
        page.reload()
        expect(page.locator(".tl")).to_have_attribute("data-span", "2592000")


def test_new_timeline_panes_take_their_range_from_the_history(app: App) -> None:
    root = {"type": "panel", "id": "p-ylist0", "panel": "list", "state": {}}
    with _open(app) as (page, _):
        young(page, 300)
        post(page, "/api/workspaces/w-young", {"name": "Young", "root": root, "expect_rev": 0})
        page.goto(f"{app.url}app/workspaces/w-young")
        page.locator('[data-pid="p-ylist0"] [data-act=split-h]').click()  # "Split right…"
        sheet(page).locator('.ws-choice[data-type="timeline"]').click()
        for key in ("Control+b", "e"):  # and one from the palette
            page.keyboard.press(key)
        page.locator('.ws-tile[data-type="timeline"]').click()
        lanes = page.locator(".wsp .tl")
        expect(lanes).to_have_count(2)
        for nth in (0, 1):
            expect(lanes.nth(nth)).to_have_attribute("data-span", "3600")
        lanes.nth(0).locator('[data-r="30d"]').click()
        page.wait_for_timeout(1500)  # the workspace saves what the person chose
        page.reload()
        expect(lanes.nth(0)).to_have_attribute("data-span", "2592000")
        expect(lanes.nth(1)).to_have_attribute("data-span", "3600")


def test_before_the_first_message_opens_at_it_and_only_missing_turns_say_so(app: App) -> None:
    with _open(app) as (page, _):
        whole = {}  # agents whose conversation is held from its first turn
        for ref in agent_refs().values():
            held = get(page, f"/api/agents/{ref}/transcript")
            if held["turns"] and not held.get("truncated_before"):
                whole[ref] = held["turns"][0]
        _ready(page, app)
        ref = next(
            r
            for r in page.locator(".tl-lab.lane").evaluate_all(
                "els => els.map((e) => e.dataset.ref)"
            )
            if r in whole
        )
        first = whole[ref]
        asked = datetime.fromisoformat(first["ts"]).timestamp() - 3  # "Started", just before

        def before(route: Any) -> None:  # the mark that came a moment before the first message
            parts = urlsplit(route.request.url)
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            query["ts"] = datetime.fromtimestamp(asked).astimezone().isoformat()
            route.continue_(url=parts._replace(query=urlencode(query)).geturl())

        page.route("**/api/history/turn?*", before)
        point = page.evaluate(
            "(ref) => { const t = document.querySelector('.tl').__tl;"
            " return t.pointOf(ref, t.lane(ref).mk[0][0]); }",
            ref,
        )
        page.mouse.click(point["x"], point["mk"])
        page.locator(".tl-panel .tl-open-at").click()
        page.wait_for_url(re.compile("turn=" + re.escape(first["id"])))
        expect(page.locator(f'.turns [data-turn="{first["id"]}"]')).to_be_visible()
        expect(toast(page, "older than")).to_have_count(0)
        page.unroute("**/api/history/turn?*", before)

        def missing(route: Any) -> None:  # the older turns are not there
            route.fulfill(json={"turn": None, "exact": False})

        page.route("**/api/history/turn?*", missing)
        page.go_back()
        page.locator(".tl-lab.lane").first.wait_for()
        wait_idle(page)
        point = page.evaluate(
            "(ref) => { const t = document.querySelector('.tl').__tl;"
            " return t.pointOf(ref, t.lane(ref).mk[0][0]); }",
            ref,
        )
        page.mouse.click(point["x"], point["mk"])
        page.locator(".tl-panel .tl-open-at").click()
        expect(toast(page, "older than")).to_be_visible()


def test_the_feed_takes_news_as_they_come_and_keeps_the_focus(app: App) -> None:
    with _open(app, size=browser.PHONE) as (page, _):
        page.goto(f"{app.url}app/timeline")  # the phone starts on the Feed
        rows = page.locator(".tl-fr")
        rows.first.wait_for()
        wait_idle(page)
        post(page, f"/api/agents/{agent_refs()['long']}/send", {"text": "fresh words here"})
        expect(rows.first).to_contain_text("fresh words here", timeout=15000)
        # older rows by the keyboard: the focus stays where it was
        count = rows.count()
        more = page.locator(".tl-more")
        page.evaluate("document.querySelector('.tl-feed').scrollTop = 0")
        more.focus()
        page.keyboard.press("Enter")
        _until(page, f"document.querySelectorAll('.tl-fr').length > {count}")
        wait_idle(page)
        active = "document.activeElement.closest('.tl-feed') !== null"
        assert page.evaluate(active), page.evaluate("document.activeElement.outerHTML")


def test_a_range_chosen_just_before_the_workspace_is_left_is_kept(shared: App) -> None:
    root = {"type": "panel", "id": "p-tleave", "panel": "timeline", "state": {}}
    other = {"type": "panel", "id": "p-tother", "panel": "list", "state": {}}
    with _open(shared) as (page, _):
        post(page, "/api/workspaces/w-tleave", {"name": "Left", "root": root, "expect_rev": 0})
        post(page, "/api/workspaces/w-tother", {"name": "Other", "root": other, "expect_rev": 0})
        page.goto(f"{shared.url}app/workspaces/w-tleave")
        lanes = page.locator('[data-pid="p-tleave"] .tl')
        expect(lanes).to_have_attribute("data-span", "604800")
        lanes.locator('[data-r="1h"]').click()
        # another workspace at once, before the range has settled
        page.evaluate(
            "history.pushState({}, '', '/app/workspaces/w-tother');"
            "dispatchEvent(new PopStateEvent('popstate'))"
        )
        page.locator('[data-pid="p-tother"]').wait_for()
        page.wait_for_timeout(1500)
        page.goto(f"{shared.url}app/workspaces/w-tleave")
        expect(lanes).to_have_attribute("data-span", "3600")


def test_over_the_real_server(agent: tuple[str, str]) -> None:  # noqa: F811
    ref, _ = agent
    with web.ServerProcess() as server, browser.browser_page() as page:
        watch = browser.watch_console(page)
        # the fake harness has no "around": the chat opens at the end instead (unsupported, 501)
        watch.allow(r"status of 501 .*/transcript\?around=")
        browser.paired_page(server, page)
        page.locator(f'.card[data-ref="{ref}"]').click()
        _say(page, "hello")
        expect(page.locator(".turns")).to_contain_text("reply: hello")
        page.get_by_role("tab", name="History").click()
        expect(page.locator(".phist .tl-hsum")).to_contain_text("7 days")
        expect(page.locator(".phist .tl-fr").first).to_be_visible()

        page.goto(f"{server.url}app/timeline")
        lab = page.locator(f'.tl-lab.lane[data-ref="{ref}"]')
        expect(lab).to_be_visible()
        time.sleep(0.5)
        lab.click()
        panel = page.locator(".tl-panel")
        expect(panel.locator(".tl-evs li").first).to_be_visible()
        panel.locator(".tl-open-at").click()
        expect(page.locator(".turns")).to_contain_text("hello")
        browser.assert_clean(watch)
