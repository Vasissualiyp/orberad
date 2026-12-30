"""The tiling view of a workspace, mounted by itself over the app's own panels."""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import expect

from agentctl_core.testing import browser, web
from agentctl_core.web.fixture import agent_refs

from . import test_real
from .conftest import App, get, phone_page, post, wait_idle

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module

agent = test_real.agent  # the fixture: a fake agent on a tmux of its own

# Mounted through a served module: the page's policy refuses an inline script. The addresses are
# those of the app's own modules, so that points and services are the running ones.
MOUNT = """
const at = (path) => new URL(path, document.querySelector('script[type=module]').src).href;
const [V, T, P, C, S, K] = await Promise.all(
  ['workspaces/view', 'workspaces/tree', 'workspaces/plan', 'kernel/points', 'sdk/index',
   'kernel/cards'].map((name) => import(at(`../${name}.js`))),
);
const host = document.createElement('div');
const area = document.createElement('div');
host.id = 'tv';
host.style.cssText = '';
for (const [k, v] of Object.entries({position: 'fixed', inset: '0', display: 'flex',
  'flex-direction': 'column', 'z-index': '5', background: 'var(--bg)'})) {
  host.style.setProperty(k, v);
}
host.append(area);
document.body.append(host);
const t = { T, P, log: [], ws: { root: null, focus: null }, write: true };
const phone = () => matchMedia('(max-width: 719px)').matches;
const redraw = () => t.view.render(t.ws);
t.set = (root) => { t.ws = { ...t.ws, root }; redraw(); };
t.panel = (type, state = {}) => T.makePanel(type, state, Math.random);
t.split = (dir, a, b, ratio = 0.5) => ({ type: 'split', dir, ratio, a, b });
t.view = V.createView(area, {
  panelItem: (type) => C.points.get('core.panels', type) ?? undefined,
  makeApi: (id) => ({ sdk: S.sdkFor('core'), id, setState() {}, close() {}, open() {} }),
  onFocus: (id) => t.log.push(['focus', id]),
  onDivider(path, delta, done) {
    t.log.push(['divider', path.join(''), delta, done]);
    if (done) t.set(T.moveDivider(t.ws.root, path, delta) ?? t.ws.root);
  },
  onEqualize(path) {
    t.log.push(['equalize', path.join('')]);
    t.set(T.equalize(t.ws.root, path));
  },
  onAction: (id, act) => t.log.push(['action', id, act]),
  menuItems: () => [{ id: 'retype', label: 'Change type…' }, { id: 'close', label: 'Close',
    danger: true }],
  canWrite: () => t.write,
  phone,
  cardOf: (ref) => K.cardOf(S.state.get(), ref),
});
redraw();
// the view fetches its styles; until they are there nothing has its place
const { loadCss } = await import(at('../kernel/css.js'));
await Promise.all(['css/workspaces.css', 'css/workspaces-small.css'].map(loadCss));
window.__t = t;
"""

# three columns: a chat with a long conversation, the list, a second chat
THREE = """([a, b]) => {
  const t = window.__t;
  const chatA = t.panel('chat', { ref: a });
  const list = t.panel('list');
  const chatB = t.panel('chat', { ref: b });
  t.ids = { a: chatA.id, list: list.id, b: chatB.id };
  t.set(t.split('h', chatA, t.split('h', list, chatB), 0.34));
}"""


def mount(page: Any) -> None:
    page.route(
        "**/__view_test.js",
        lambda route: route.fulfill(content_type="text/javascript", body=MOUNT),
    )
    page.add_script_tag(type="module", url="/__view_test.js")
    page.wait_for_function("() => window.__t !== undefined")


def pane(page: Any, key: str) -> Any:
    pid = page.evaluate("k => window.__t.ids[k]", key)
    return page.locator(f'section.wsp[data-pid="{pid}"]')


def three(page: Any) -> None:
    refs = agent_refs()
    page.evaluate(THREE, [refs["long"], refs["unseen"]])
    expect(pane(page, "a").locator(".turn").first).to_be_visible()
    expect(pane(page, "b").locator(".composer textarea")).to_be_visible()
    wait_idle(page)


def width(page: Any, key: str) -> float:
    return pane(page, key).bounding_box()["width"]


def test_the_saved_pair_has_its_buttons_and_a_missing_plugin_says_so(app: App) -> None:
    with app.page() as (page, _):
        saved = {w["id"]: w for w in get(page, "/api/workspaces")["workspaces"]}
        mount(page)
        page.evaluate("root => window.__t.set(root)", saved["w-review"]["root"])
        heads = page.locator(".wsp-h")
        expect(heads).to_have_count(2)
        for act in ("split-h", "split-v", "grip", "close"):
            expect(heads.first.locator(f"[data-act={act}]")).to_have_count(1)
        paths = [
            heads.first.locator(f"[data-act={act}] path").get_attribute("d")
            for act in ("split-h", "split-v")
        ]
        assert paths[0] != paths[1]
        page.evaluate("root => window.__t.set(root)", saved["w-plugin"]["root"])
        expect(page.locator(".ws-missing")).to_contain_text("“x-missing”")
        expect(page.locator(".wsp .composer textarea")).to_be_visible()
        page.locator(".ws-missing button", has_text="Close panel").click()
        assert page.evaluate("() => window.__t.log.at(-1)") == ["action", "p-missing1", "close"]


def test_nothing_moves_in_the_dom(app: App) -> None:
    """Scroll, draft, caret and focus of a pane survive every change of the layout."""
    with app.page(size={"viewport": {"width": 1440, "height": 900}}) as (page, _):
        mount(page)
        three(page)
        box = pane(page, "a").locator(".composer textarea")
        box.fill("hello world")
        box.evaluate("e => e.setSelectionRange(9, 9)")
        log = pane(page, "a").locator(".log")
        log.evaluate("e => (e.scrollTop = Math.floor((e.scrollHeight - e.clientHeight) / 2))")
        wait_idle(page)
        scrolled = log.evaluate("e => e.scrollTop")
        assert scrolled > 100
        box.focus()
        box.evaluate("e => e.setSelectionRange(9, 9)")
        page.evaluate("""() => {
          const t = window.__t;
          t.removed = 0;
          const area = document.querySelector('.ws-area');
          new MutationObserver((list) => {
            for (const m of list) for (const n of m.removedNodes) {
              if (n.matches?.('.wsp')) t.removed += 1;
            }
          }).observe(area, { childList: true, subtree: true });
          const a = area.querySelector(`[data-pid="${t.ids.a}"]`);
          a.__mark = true;
        }""")
        steps = [
            "t.set(t.T.split(t.ws.root, t.ids.b, 'h', 'after', t.panel('inbox')))",
            "t.set(t.T.move(t.ws.root, t.ids.b, t.ids.list, 'left'))",
            "t.set(t.T.swap(t.ws.root, t.ids.list, t.ids.b))",
            "t.set(t.T.moveRoot(t.ws.root, t.ids.list, 'bottom'))",
            "t.set(t.T.setRatio(t.ws.root, [], 0.6))",
            "t.set(t.T.moveDivider(t.ws.root, [], -0.05))",
            "t.view.setEdit(true)",
            "t.view.setEdit(false)",
        ]
        for step_ in steps:
            page.evaluate(f"() => {{ const t = window.__t; {step_}; }}")
            wait_idle(page)
            state = page.evaluate("""() => {
              const t = window.__t;
              const a = document.querySelector(`[data-pid="${t.ids.a}"]`);
              const field = a.querySelector('.composer textarea');
              return [a.__mark, a.querySelector('.log').scrollTop, field.value,
                field.selectionStart, document.activeElement === field, t.removed];
            }""")
            assert state[0] and abs(state[1] - scrolled) <= 1, (step_, state)
            assert state[2:] == ["hello world", 9, True, 0], (step_, state)


def test_adding_and_closing_touches_no_other_pane(app: App) -> None:
    with app.page() as (page, _):
        mount(page)
        three(page)
        for key in ("a", "b"):
            pane(page, key).evaluate("e => (e.__mark = true)")
        page.evaluate("""() => {
          const t = window.__t;
          t.added = t.panel('inbox');
          t.set(t.T.split(t.ws.root, t.ids.list, 'v', 'after', t.added));
        }""")
        dividers = page.locator(".wsd")
        expect(dividers).to_have_count(3)
        page.evaluate("() => { const t = window.__t; t.set(t.T.close(t.ws.root, t.added.id)); }")
        expect(dividers).to_have_count(2)
        paths = dividers.evaluate_all("els => els.map(e => e.dataset.path).sort()")
        assert paths == ["", "b"]
        for key in ("a", "b"):
            assert pane(page, key).evaluate("e => e.__mark")
        expect(page.locator(".wsp")).to_have_count(3)


def test_a_divider_moves_only_its_two_neighbours(app: App) -> None:
    with app.page() as (page, _):
        mount(page)
        three(page)
        before = [width(page, key) for key in ("a", "list", "b")]
        divider = page.locator('.wsd[data-path=""]')
        now = int(divider.get_attribute("aria-valuenow"))
        box = divider.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 120, y, steps=5)
        assert abs(width(page, "a") - before[0] - 120) < 3  # live, before release
        page.mouse.up()
        after = [width(page, key) for key in ("a", "list", "b")]
        assert abs(after[2] - before[2]) <= 1
        assert abs(after[1] - before[1] + 120) < 3
        assert int(divider.get_attribute("aria-valuenow")) > now
        assert page.evaluate("() => window.__t.log.filter(e => e[0] === 'divider').at(-1)[3]")
        # Esc puts a held divider back
        box = divider.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 90, y, steps=4)
        page.keyboard.press("Escape")
        page.mouse.up()
        assert abs(width(page, "a") - after[0]) <= 1
        # so does a drag the browser takes away (a scroll, a second finger, a system gesture)
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 90, y, steps=4)
        divider.dispatch_event("pointercancel", {"pointerId": 1, "bubbles": True})
        page.mouse.up()
        assert abs(width(page, "a") - after[0]) <= 1
        # the keys, and a double click makes the run even
        divider.focus()
        page.keyboard.press("Shift+ArrowLeft")
        assert after[0] - width(page, "a") > 40
        page.keyboard.press("Home")
        assert width(page, "a") < 150
        divider.dblclick()
        even = [width(page, key) for key in ("a", "list", "b")]
        assert max(even) - min(even) <= 1


def test_hit_zones_and_the_preview(app: App) -> None:
    with app.page() as (page, _):
        mount(page)
        three(page)
        found = page.evaluate("""() => {
          const t = window.__t;
          const r = document.querySelector(`[data-pid="${t.ids.list}"]`).getBoundingClientRect();
          const at = (fx, fy) => t.view.hitAt(r.left + r.width * fx, r.top + r.height * fy)?.zone;
          return [at(0.05, 0.5), at(0.5, 0.5), at(0.95, 0.5), at(0.5, 0.03), at(0.5, 0.97)];
        }""")
        assert found == ["left", "center", "right", "top", "bottom"]
        gutter = page.evaluate("""() => {
          const t = window.__t;
          t.view.setEdit(true);
          const r = document.querySelector('.ws-area').getBoundingClientRect();
          return t.view.hitAt(r.left + 8, r.top + r.height / 2);
        }""")
        assert gutter == {"to": None, "zone": "left", "gutter": True}
        expect(page.locator(".ws-gut")).to_have_count(4)
        page.evaluate("""() => {
          const t = window.__t;
          const hit = { to: t.ids.list, zone: 'left' };
          t.view.showPreview({ act: 'split', label: 'Split left', zone: 'left' }, hit);
        }""")
        preview = page.locator(".wsz-prev")
        expect(preview).to_be_visible()
        assert len(preview.locator("polygon").get_attribute("points").split()) == 4
        expect(preview.locator(".wsz-lab")).to_have_text("Split left")
        assert abs(preview.bounding_box()["width"] - width(page, "list") / 2) <= 2
        page.evaluate("() => window.__t.view.showPreview(null)")
        expect(preview).to_be_hidden()
        # read only: no target, no way to change anything, inert dividers
        page.evaluate("() => { const t = window.__t; t.write = false; t.view.setEdit(true); }")
        page.evaluate("() => window.__t.set(window.__t.ws.root)")
        assert page.evaluate("() => window.__t.view.hitAt(400, 300)") is None
        expect(page.locator("[data-act=close], [data-act=split-h]")).to_have_count(0)
        expect(page.locator(".wsd.inert")).to_have_count(2)


def test_the_menu_of_a_pane(app: App) -> None:
    with app.page() as (page, _):
        mount(page)
        three(page)
        head = pane(page, "list").locator(".wsp-h")
        head.click(button="right", position={"x": 60, "y": 12})
        menu = page.get_by_role("menu")
        expect(menu.get_by_role("menuitem")).to_have_text(["Change type…", "Close"])
        page.keyboard.press("Escape")
        expect(menu).to_have_count(0)
        grip = pane(page, "list").locator(".wsp-grip")
        grip.click()  # a mouse click only focuses
        expect(menu).to_have_count(0)
        expect(pane(page, "list")).to_have_class("wsp focus")
        grip.press("Enter")
        menu.get_by_role("menuitem", name="Change type…").click()
        last = page.evaluate("() => window.__t.log.at(-1)")
        assert last == ["action", page.evaluate("() => window.__t.ids.list"), "retype"]


def test_a_phone_shows_one_pane_and_keeps_the_others(app: App) -> None:
    with phone_page(app) as (page, _):
        mount(page)
        refs = agent_refs()
        seen = []
        page.on("request", lambda r: r.url.endswith("/seen") and seen.append(r.url))
        page.evaluate(THREE, [refs["permission"], refs["unseen"]])
        expect(page.locator(".ws-tab")).to_have_count(3)
        expect(page.locator(".wsd")).to_have_count(0)
        expect(page.locator(".wsp:visible")).to_have_count(1)
        expect(page.locator(".ws-tab-dot")).to_have_count(1)
        # a chat in a tab that is not shown does not count as looked at
        expect(pane(page, "b").locator(".turn").first).to_be_attached()
        page.wait_for_timeout(1500)  # longer than the dwell that marks a chat as seen
        assert seen == []
        page.locator(".ws-tab").first.tap()
        page.evaluate(THREE, [refs["long"], refs["permission"]])
        expect(page.locator(".ws-tab")).to_have_count(3)
        page.locator(".ws-tab").first.tap()
        log = pane(page, "a").locator(".log")
        expect(pane(page, "a").locator(".turn").first).to_be_visible()
        wait_idle(page)
        box = pane(page, "a").locator(".composer textarea")
        box.fill("half written")
        log.evaluate("e => (e.scrollTop = Math.floor((e.scrollHeight - e.clientHeight) / 2))")
        scrolled = log.evaluate("e => e.scrollTop")
        page.locator(".ws-tab").nth(1).tap()
        expect(pane(page, "a")).to_be_hidden()
        expect(pane(page, "list")).to_be_visible()
        page.locator(".ws-tab").first.tap()
        expect(box).to_have_value("half written")
        assert abs(log.evaluate("e => e.scrollTop") - scrolled) <= 1
        assert page.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )


def test_a_saved_workspace_of_the_real_server(agent: tuple[str, str]) -> None:
    ref, _ = agent
    chat = {"type": "panel", "id": "p-realchat", "panel": "chat", "state": {"ref": ref}}
    listing = {"type": "panel", "id": "p-reallist", "panel": "list", "state": {}}
    root = {"type": "split", "dir": "h", "ratio": 0.6, "a": chat, "b": listing}
    with web.ServerProcess() as server, browser.browser_page() as page:
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        post(page, "/api/workspaces/w-real", {"name": "Real", "root": root})
        saved = {w["id"]: w for w in get(page, "/api/workspaces")["workspaces"]}
        mount(page)
        page.evaluate("root => window.__t.set(root)", saved["w-real"]["root"])
        held = page.locator('[data-pid="p-realchat"]')
        box = held.locator(".composer textarea")
        box.fill("hello")
        box.press("Enter")
        expect(held.locator(".turns")).to_contain_text("reply: hello")
        expect(held.locator(".wsp-t")).to_have_text(re.compile(r"\S"))
        expect(page.locator(f'[data-pid="p-reallist"] .card[data-ref="{ref}"]')).to_be_visible()
        browser.assert_clean(watch)
