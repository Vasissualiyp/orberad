"""The web app in real browsers, over `orberad web serve --fixture` as a real process."""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from orberad.testing import browser, web

SERVE = ("--fixture", "--seed", "0", "--clock", "manual")

_FETCH = """async ([path, body]) => {
  const session = await (await fetch('/api/session')).json();
  const init = body === null ? {} : {
    method: 'POST',
    headers: {'content-type': 'application/json', 'x-orberad-csrf': session.csrf,
              'x-orberad-via': 'click'},
    body: JSON.stringify(body),
  };
  const answer = await fetch(path, init);
  return [answer.status, await answer.json().catch(() => null)];
}"""


# counts the requests under way, for wait_idle; the event stream is not one of them
_IN_FLIGHT = """(() => {
  window.__inflight = 0;
  const done = () => { window.__inflight -= 1; };
  const fetch = window.fetch.bind(window);
  window.fetch = (...args) => {
    window.__inflight += 1;
    return fetch(...args).finally(done);
  };
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (body) {
    window.__inflight += 1;
    this.addEventListener('loadend', done, {once: true});
    return send.call(this, body);
  };
})();"""


@dataclass
class App:
    """A running fixture server and the browser pages opened on it."""

    env: dict[str, str]
    server: Any
    watches: list[browser.ConsoleWatch] = field(default_factory=list)

    @property
    def url(self) -> str:
        return self.server.url

    @contextmanager
    def page(
        self,
        engine: str = "chromium",
        size: dict[str, Any] = browser.DESKTOP,
        theme: str = "light",
        *,
        pair: bool = True,
        link: str | None = None,
    ) -> Iterator[tuple[Any, browser.ConsoleWatch]]:
        """A browser page, paired and on the list. The `app` fixture checks its console."""
        with browser.browser_page(engine, size, theme) as page:
            watch = browser.watch_console(page)
            page.add_init_script(_IN_FLIGHT)
            self.watches.append(watch)
            if pair:
                browser.paired_page(self.server, page, link)
            yield page, watch


def get(page: Any, path: str) -> Any:
    status, data = page.evaluate(_FETCH, [path, None])
    assert status == 200, (path, status, data)
    return data


def post(page: Any, path: str, body: dict[str, Any]) -> Any:
    status, data = page.evaluate(_FETCH, [path, body])
    assert status in (200, 204), (path, status, data)
    return data


def pair_link(app: App, **fields: Any) -> str:
    """A further pairing link, made by the owner in a browser of their own."""
    with app.page() as (page, _):
        return post(page, "/api/pair", {"via": "click", **fields})["link"]


def step(page: Any, seconds: float = 0, steps: int = 0) -> Any:
    return post(page, "/api/x/fixture/step", {"seconds": seconds, "steps": steps})


fixture_step = step


def fault(page: Any, method: str, error: str, count: int = 1) -> None:
    """Make the next `count` calls of a backend method fail."""
    post(page, "/api/x/fixture/fault", {"method": method, "error": error, "count": count})


def sheet(page: Any) -> Any:
    return page.locator(".sheet[open]")


def menu_item(page: Any, label: str) -> Any:
    return page.get_by_role("menuitem", name=label, exact=True)


def toast(page: Any, text: str | None = None) -> Any:
    found = page.locator(".toast")
    return found if text is None else found.filter(has_text=text)


def ribbon(page: Any) -> list[dict[str, Any]]:
    """The slots of a phone's ribbon, in order."""
    return page.eval_on_selector_all(
        ".ribbon [data-slot]",
        """slots => slots.map(e => ({
          id: e.dataset.slot,
          enabled: e.getAttribute('aria-disabled') !== 'true' && !e.disabled,
          active: e.hasAttribute('aria-current') || e.getAttribute('aria-pressed') === 'true',
          badge: e.querySelector('.ribbon-badge')?.textContent ?? '',
          dot: Boolean(e.querySelector('.ribbon-dot')),
        }))""",
    )


def _touch(session: Any, kind: str, x: float = 0, y: float = 0) -> None:
    points = [] if kind == "touchEnd" else [{"x": x, "y": y}]
    session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})


def _centre(locator: Any) -> tuple[float, float]:
    box = locator.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def swipe(page: Any, locator: Any, dx: float, dy: float = 0, steps: int = 8) -> None:
    """A finger from the middle of the element by (dx, dy). Chromium, a page with touch."""
    x, y = _centre(locator)
    session = page.context.new_cdp_session(page)
    _touch(session, "touchStart", x, y)
    for step_ in range(1, steps + 1):
        _touch(session, "touchMove", x + dx * step_ / steps, y + dy * step_ / steps)
    _touch(session, "touchEnd")
    session.detach()


def long_press(page: Any, locator: Any, ms: int = 600) -> None:
    """A finger held on the element for longer than a long press takes."""
    x, y = _centre(locator)
    session = page.context.new_cdp_session(page)
    _touch(session, "touchStart", x, y)
    page.evaluate("ms => new Promise(done => setTimeout(done, ms))", ms)
    _touch(session, "touchEnd")
    session.detach()


BUSY = """ms => { setTimeout(() => {
  const from = performance.now();
  while (performance.now() - from < ms);
}, 0); }"""


def hold_on_a_busy_page(
    page: Any, locator: Any, *, busy_ms: int, held_ms: int, busy_first: bool = True
) -> None:
    """A finger held by this process's clock, on a page that is busy when the finger comes, or
    (`busy_first` false) that gets busy right after it."""
    x, y = _centre(locator)
    session = page.context.new_cdp_session(page)
    if busy_first:
        page.evaluate(BUSY, busy_ms)
    lift = time.monotonic() + held_ms / 1000
    _touch(session, "touchStart", x, y)
    if not busy_first:
        page.evaluate(BUSY, busy_ms)
    time.sleep(max(0.0, lift - time.monotonic()))
    _touch(session, "touchEnd")
    session.detach()


def _point(target: Any) -> tuple[float, float]:
    """A place to drag from or to: an (x, y) pair, or the middle of a locator."""
    return target if isinstance(target, tuple) else _centre(target)


def mouse_drag(page: Any, src: Any, dst: Any, steps: int = 12) -> None:
    """The mouse from `src` to `dst` with its button held, in `steps` moves."""
    x, y = _point(src)
    page.mouse.move(x, y)
    page.mouse.down()
    to_x, to_y = _point(dst)
    page.mouse.move(to_x, to_y, steps=steps)
    page.mouse.up()


def touch_drag(page: Any, src: Any, dst: Any, steps: int = 12) -> None:
    """A finger from `src` to `dst`. Chromium, a page with touch."""
    x, y = _point(src)
    to_x, to_y = _point(dst)
    session = page.context.new_cdp_session(page)
    _touch(session, "touchStart", x, y)
    for step_ in range(1, steps + 1):
        _touch(session, "touchMove", x + (to_x - x) * step_ / steps, y + (to_y - y) * step_ / steps)
    _touch(session, "touchEnd")
    session.detach()


def node(page: Any, ref: str) -> Any:
    """An agent in the graph."""
    return page.locator(f'.graph-svg [data-ref="{ref}"]')


def circle(page: Any, gid: str) -> Any:
    """A group's circle in the graph."""
    return page.locator(f'.graph-svg [data-gid="{gid}"]')


@contextmanager
def graph_page(
    app: App, size: dict[str, Any] = browser.DESKTOP
) -> Iterator[tuple[Any, browser.ConsoleWatch]]:
    """A paired page whose device has chosen the graph view."""
    with app.page(size=size) as (page, watch):
        page.evaluate("() => localStorage.setItem('orberad.view', JSON.stringify('graph'))")
        page.reload()
        page.locator(".graph-svg").wait_for()
        yield page, watch


@contextmanager
def phone_page(app: App, theme: str = "light") -> Iterator[tuple[Any, browser.ConsoleWatch]]:
    """A paired page of a phone, with touch."""
    with app.page(size=browser.PHONE, theme=theme) as opened:
        yield opened


def wait_idle(page: Any) -> None:
    """Until no request is under way and the page has painted twice."""
    page.wait_for_function("() => window.__inflight === 0")
    page.evaluate(
        "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
    )


def retry(page: Any) -> None:
    """Press "Retry now". A page that came back by itself meanwhile has hidden it: no matter."""
    page.locator(".conn button").evaluate("button => button.click()")


def card(page: Any, ref: str) -> Any:
    return page.locator(f'.card[data-ref="{ref}"]')


def choose(page: Any, group: str, name: str, tap: bool = False) -> None:
    """Press an icon of the list header; where only the pressed one shows, step through them."""
    # a hidden icon is not in the accessibility tree: found by its label
    icons = page.locator(f'.icon-choice[aria-label="{group}"]')
    target = icons.locator(f'button[aria-label="{name}"]')
    for _ in range(3):
        if target.get_attribute("aria-pressed") == "true":
            return
        press = target if target.is_visible() else icons.locator('[aria-pressed="true"]')
        press.tap() if tap else press.click()
    assert target.get_attribute("aria-pressed") == "true"


def by_rank(page: Any, tap: bool = False) -> None:
    choose(page, "Order", "By rank", tap)


def open_agent(page: Any, ref: str) -> None:
    target = card(page, ref)
    page.locator(".list .card, .list .sec-head").first.wait_for()
    if not target.count():
        by_rank(page)
    target.click()
    page.wait_for_url(re.compile(re.escape(ref) + "$"))
    page.locator(".chat-title").filter(has_text=re.compile(r"\S")).wait_for()


def turn_ids(page: Any) -> list[str]:
    return page.eval_on_selector_all(".turns > [data-turn]", "n => n.map(e => e.dataset.turn)")


@contextmanager
def _served(env: dict[str, str], *more: str) -> Iterator[App]:
    """A server of its own, and after it the check of every console it was looked at with."""
    app = App(env, web.ServerProcess(*SERVE, *more, env=env))
    try:
        yield app
    finally:
        app.server.stop()
    for watch in app.watches:
        browser.assert_clean(watch)


@pytest.fixture
def app_env(tmp_path: Path) -> dict[str, str]:
    """More environment for the server of one test; override or extend in a module."""
    return {}


@pytest.fixture
def app(tmp_path: Path, app_env: dict[str, str]) -> Iterator[App]:
    env = {"ORBERAD_HOME": str(tmp_path / "orberad"), "ORBERAD_HOST_NAME": "box1", **app_env}
    with _served(env) as served:
        yield served


@pytest.fixture(scope="module")
def crowd_app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:
    """A fleet of about two hundred agents, one server for the tests of a module."""
    home = tmp_path_factory.mktemp("crowd") / "orberad"
    env = {"ORBERAD_HOME": str(home), "ORBERAD_HOST_NAME": "box1"}
    with _served(env, "--crowd", "180") as served:
        yield served


@pytest.fixture(scope="module")
def one_browser() -> Iterator[None]:
    """The pages of a module come from one browser each engine (pytestmark usefixtures)."""
    with browser.shared_browsers():
        yield
