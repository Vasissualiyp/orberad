"""Notifications in a real browser: turning push on and off, what is kept, notes while the app is
open, what a click and a typed reply do, installing, and the whole way on the real server.

No push service is involved: the page's PushManager is a stand-in that hands out an endpoint on a
fake service of this machine, and the worker's own handlers are run with made-up events."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from playwright.sync_api import expect

from agentctl_core.auth.pairing import Pairing
from agentctl_core.testing import browser, web
from agentctl_core.testing.fakepush import FakePush
from agentctl_core.web.cmd import new_pairing

from .conftest import App, _served, post, step, toast, wait_idle
from .test_login import host_paths
from .test_real import agent  # noqa: F401 - the fixture of a real, fake-harness agent

pytestmark = pytest.mark.usefixtures("one_browser")  # one browser for the module

PERMISSION = "box1/claude-fx02"  # the fixture's agent at a permission prompt
ENV = {"ACTL_PUSH_LOOPBACK": "1", "ACTL_HOST_NAME": "box1"}

# the browser's side of push, in the page: its own subscribe() would contact the vendor
STUB = """(([endpoint, p256dh, auth, first]) => {
  const keep = window.localStorage;
  let permission = keep.getItem('t.perm') || first;
  Object.defineProperty(Notification, 'permission', {get: () => permission, configurable: true});
  // the browser's settings, changed by the test while the page stays
  const status = new EventTarget();
  const state = () => (permission === 'default' ? 'prompt' : permission);
  Object.defineProperty(status, 'state', {get: state});
  const query = navigator.permissions.query.bind(navigator.permissions);
  navigator.permissions.query = (d) =>
    d?.name === 'notifications' ? Promise.resolve(status) : query(d);
  window.__permission = (next) => {
    permission = next;
    keep.setItem('t.perm', next);
    status.dispatchEvent(new Event('change'));
  };
  Notification.requestPermission = async () => {
    if (permission === 'default') permission = 'granted';
    keep.setItem('t.perm', permission);
    return permission;
  };
  const make = () => ({
    endpoint,
    options: {applicationServerKey: new Uint8Array(JSON.parse(keep.getItem('t.key'))).buffer},
    unsubscribe: async () => (keep.removeItem('t.sub'), true),
    toJSON: () => ({endpoint, expirationTime: null, keys: {p256dh, auth}}),
  });
  const manager = {
    getSubscription: async () => (keep.getItem('t.sub') ? make() : null),
    subscribe: async (options) => {
      keep.setItem('t.sub', '1');
      const key = Array.from(new Uint8Array(options.applicationServerKey));
      keep.setItem('t.key', JSON.stringify(key));
      return make();
    },
  };
  Object.defineProperty(ServiceWorkerRegistration.prototype, 'pushManager',
                        {get: () => manager, configurable: true});
})"""


@pytest.fixture(scope="module")
def push() -> Iterator[FakePush]:
    with FakePush() as service:
        yield service


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:
    home = tmp_path_factory.mktemp("push") / "actl"
    with _served({"ACTL_HOME": str(home), **ENV}) as served:
        yield served


class Browser:
    """What one browser of a test was given: its keys and its place at the push service."""

    def __init__(self, push: FakePush, name: str) -> None:
        self.private, self.p256dh, self.auth = push.browser_keys()
        self.push, self.name = push, name

    def install(self, page: Any, permission: str = "default") -> None:
        args = [self.push.endpoint(self.name), self.p256dh, self.auth, permission]
        page.add_init_script(f"{STUB}({json.dumps(args)})")

    def received(self) -> list[dict[str, Any]]:
        got = [m for m in self.push.received if m["path"] == f"/push/{self.name}"]
        return [json.loads(self.push.decrypt(m["body"], self.private, self.auth)) for m in got]


@contextmanager
def opened(app: App, device: Browser, permission: str = "default", **more: Any) -> Iterator[Any]:
    """A newly paired browser with the stand-in; anything that would leave this machine fails."""
    with app.page(pair=False, **more) as (page, _):
        outside: list[str] = []
        page.context.on(
            "request",
            lambda r: outside.append(r.url) if not r.url.startswith(app.url) else None,
        )
        device.install(page, permission)
        browser.paired_page(app.server, page, link(app))
        yield page
        assert outside == []


def link(app: App, role: str = "owner") -> str:
    """A pairing link made on the server's machine, for one more device."""
    code = new_pairing(Pairing(host_paths(app)), app.url.rstrip("/"), name="", role=role)
    return code["link"]


def until(done: Any, seconds: float = 10.0) -> Any:
    deadline = time.monotonic() + seconds
    while not (found := done()):
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.05)
    return found


def show(page: Any, app: App) -> None:
    page.goto(f"{app.url}app/notifications")
    page.locator(".notify-state").wait_for()


def switch(page: Any, name: str) -> Any:
    return page.get_by_role("switch", name=name, exact=True)


def focused(page: Any, on: bool) -> None:
    """As if another window took the keyboard, or gave it back."""
    with page.expect_response(lambda r: r.url.endswith("/api/notify/presence")):
        page.evaluate(
            """(on) => { document.hasFocus = () => on;
              window.dispatchEvent(new Event(on ? 'focus' : 'blur')); }""",
            on,
        )


def worker(page: Any) -> Any:
    found = page.context.service_workers or [page.context.wait_for_event("serviceworker")]
    page.evaluate("() => navigator.serviceWorker.ready.then(() => 1)")
    sw = found[0]
    # No window may be focused from a made-up click, and the worker of the headless shell that the
    # tests run dies on the badge (the full browser does not).
    sw.evaluate(
        """() => { WindowClient.prototype.focus = async function () { return this; };
          self.__badges = [];
          navigator.setAppBadge = async (n) => { self.__badges.push(n); };
          navigator.clearAppBadge = async () => { self.__badges.push(0); }; }"""
    )
    return sw


def click(sw: Any, data: dict[str, Any], action: str = "", reply: str = "") -> None:
    """The worker's notificationclick handler, as a click on such a notification runs it."""
    sw.evaluate(
        """async ([data, action, reply]) => {
          const event = new Event('notificationclick');
          let done;
          Object.assign(event, {action, reply, notification: {data, close() {}},
                                waitUntil: (p) => { done = p; }});
          self.dispatchEvent(event);
          await done;
        }""",
        [data, action, reply],
    )


def data_of(ref: str) -> dict[str, str]:
    return {"url": f"/app/agents/{ref}", "since": ""}


def test_a_late_answer_to_a_switch_does_not_undo_the_mute(shared: App, push: FakePush) -> None:
    device = Browser(push, "late")
    held: list[Any] = []
    with opened(shared, device) as page:
        show(page, shared)
        page.get_by_role("button", name="Turn on for this device").click()
        state = page.locator(".notify-state")
        expect(state).to_have_text("On for this device.")
        # the server has saved the switch, its answer is still on the way
        page.route("**/api/notify/settings", lambda r: held.append((r, r.fetch())))
        switch(page, "Finished").uncheck()
        page.wait_for_timeout(300)
        page.get_by_role("button", name="Mute for 1 hour").click()
        page.wait_for_timeout(500)
        [(route, answer)] = held
        route.fulfill(response=answer)
        wait_idle(page)
        expect(state).to_contain_text("muted until")


def test_turning_it_on_testing_it_and_what_is_kept(shared: App, push: FakePush) -> None:
    device = Browser(push, "one")
    with opened(shared, device) as page:
        show(page, shared)
        state = page.locator(".notify-state")
        expect(state).to_have_text("Off on this device.")
        expect(page.locator(".notify-vendor")).to_contain_text("push service")
        page.get_by_role("button", name="Turn on for this device").click()
        expect(state).to_have_text("On for this device.")
        page.get_by_role("button", name="Send a test").click()
        expect(page.locator(".notify-answer")).to_have_text("Sent (201).")
        assert [n["title"] for n in device.received()] == ["Test notification"]
        expect(toast(page, "Test notification")).to_be_visible()

        switch(page, "Finished").uncheck()
        switch(page, "Hit a usage limit").check()
        switch(page, "Show message text on the lock screen").check()
        switch(page, "Quiet hours").check()
        page.get_by_label("Quiet from").fill("23:15")
        page.get_by_label("Quiet to").fill("06:45")
        page.get_by_role("button", name="Mute for 1 hour").click()
        expect(state).to_contain_text("muted until")
        wait_idle(page)
        show(page, shared)
        expect(state).to_contain_text("On, muted until")
        expect(switch(page, "Finished")).not_to_be_checked()
        expect(switch(page, "Hit a usage limit")).to_be_checked()
        expect(switch(page, "Show message text on the lock screen")).to_be_checked()
        expect(page.get_by_label("Quiet from")).to_have_value("23:15")
        expect(page.get_by_label("Quiet to")).to_have_value("06:45")
        page.get_by_role("button", name="Unmute").click()
        expect(state).to_have_text("On for this device.")

        push.status = 410
        try:
            page.get_by_role("button", name="Send a test").click()
            expect(page.locator(".notify-answer")).to_contain_text("subscription was removed")
        finally:
            push.status = 201
        expect(state).to_have_text("Allowed, not subscribed on this device.")
        page.get_by_role("button", name="Turn on for this device").click()
        expect(state).to_have_text("On for this device.")
        page.get_by_role("button", name="Turn off on this device").click()
        expect(state).to_have_text("Allowed, not subscribed on this device.")
        assert page.evaluate("localStorage.getItem('t.sub')") is None
        assert not page.evaluate(
            "() => fetch('/api/notify').then((r) => r.json()).then((s) => s.subscribed)"
        )


def test_a_blocked_permission_says_how_to_allow_it_and_follows_the_browser(
    shared: App, push: FakePush
) -> None:
    with opened(shared, Browser(push, "denied"), "denied") as page:
        sent: list[str] = []
        page.on("request", lambda r: sent.append(r.url) if "subscribe" in r.url else None)
        show(page, shared)
        expect(page.locator(".notify-state")).to_contain_text("Blocked")
        on = page.get_by_role("button", name="Turn on for this device")
        expect(on).to_be_disabled()
        hint = page.locator(".notify-blocked")
        expect(hint).to_contain_text("Site settings")
        # allowed again in the browser's settings: the page follows without a reload
        page.evaluate("window.__permission('default')")
        expect(on).to_be_enabled()
        expect(hint).to_be_hidden()
        page.evaluate("window.__permission('denied')")
        expect(on).to_be_disabled()
        assert sent == []


def test_a_focused_page_gets_a_toast_and_no_push_and_a_blurred_one_a_push(
    shared: App, push: FakePush
) -> None:
    device = Browser(push, "presence")
    with opened(shared, device) as page:
        show(page, shared)
        page.get_by_role("button", name="Turn on for this device").click()
        expect(page.locator(".notify-state")).to_have_text("On for this device.")
        page.goto(f"{shared.url}app/agents")
        # the client starts a moment after the fleet, and says at once that someone looks
        with page.expect_response(lambda r: r.url.endswith("/api/notify/presence")):
            pass
        wait_idle(page)
        step(page, seconds=13)  # an agent asks for permission
        expect(toast(page, "needs permission")).to_be_visible()
        assert device.received() == []
        expect(page.locator('.rail [data-page="notifications"] .rail-count')).to_be_visible()

        focused(page, False)
        step(page, seconds=17)  # it finishes
        until(device.received)
        assert any(n["title"].endswith("finished") for n in device.received())

        focused(page, True)
        toast(page, "needs permission").get_by_role("button", name="Open").click()
        page.wait_for_url("**/app/agents/box1/claude-fx13")
        page.locator('.rail [data-page="notifications"]').click()
        expect(page.locator(".notify-recent button").first).to_be_visible()
        expect(page.locator('.rail [data-page="notifications"] .rail-count')).to_be_hidden()


def test_a_click_opens_the_agent_in_the_app_or_in_the_workspace(
    shared: App, push: FakePush
) -> None:
    with opened(shared, Browser(push, "click")) as page:
        page.goto(f"{shared.url}app/settings")
        sw = worker(page)
        click(sw, data_of(PERMISSION), "open")
        page.wait_for_url(f"**/app/agents/{PERMISSION}")

        page.goto(f"{shared.url}app/workspaces")
        page.locator(".ws-area .chat, .ws-area .list").first.wait_for()
        click(sw, data_of("box1/codex-fx03"))
        expect(page.locator(".ws-area .chat")).to_have_count(1)
        expect(page.locator(".ws-area .chat")).to_contain_text("docs")
        assert "/app/workspaces" in page.url


def test_a_typed_reply_is_offered_and_sent_only_on_a_tap(shared: App, push: FakePush) -> None:
    ref = "box1/codex-fx03"
    with opened(shared, Browser(push, "reply")) as page:
        sent: list[str] = []
        carried: list[str] = []

        def look(request: Any) -> None:
            if request.url.endswith("/send"):
                sent.append(request.post_data or "")
            if "zebra" in request.url + (request.post_data or ""):
                carried.append(request.url)

        page.on("request", look)
        page.goto(f"{shared.url}app/agents/{ref}#reply=zebra%20one")
        box = page.get_by_role("textbox", name="Reply")
        expect(box).to_have_value("zebra one")
        assert page.evaluate("location.hash") == ""
        page.get_by_role("button", name="Cancel").click()
        expect(box).to_have_count(0)
        assert sent == [] and carried == []

        sw = worker(page)
        before = page.url
        click(sw, data_of(ref), "reply", "zebra two")
        expect(box).to_have_value("zebra two")
        assert page.url == before and sent == [] and carried == []
        page.locator(".sheet[open] .notify-send").click()
        expect(toast(page, "Sent to")).to_be_visible()
        assert len(sent) == 1 and json.loads(sent[0])["text"] == "zebra two"

        click(sw, data_of(PERMISSION), "reply", "yes")
        expect(page.locator(".sheet[open]")).to_contain_text("asking for permission")
        expect(page.locator(".sheet[open] .notify-send")).to_be_disabled()
        assert len(sent) == 1


def test_installing_and_a_viewer(shared: App, push: FakePush) -> None:
    with opened(shared, Browser(push, "install")) as page:
        show(page, shared)
        row = page.locator(".notify-part", has_text="Install as app")
        expect(row).to_be_hidden()
        page.evaluate(
            """() => { window.__prompted = 0;
              const event = new Event('beforeinstallprompt', {cancelable: true});
              event.prompt = async () => (window.__prompted++, {outcome: 'accepted'});
              window.dispatchEvent(event); }"""
        )
        expect(row).to_be_visible()
        row.get_by_role("button", name="Install").click()
        expect(row).to_be_hidden()
        assert page.evaluate("window.__prompted") == 1
        manifest = page.evaluate(
            "() => fetch(document.querySelector('link[rel=manifest]').href).then((r) => r.json())"
        )
        assert manifest["display"] == "standalone" and manifest["start_url"].startswith("/app/")
        metas = page.evaluate(
            "[...document.querySelectorAll('meta[name=theme-color]')].map((m) => m.content)"
        )
        assert len(set(metas)) == 2
        page.add_init_script(
            "Object.defineProperty(navigator, 'userAgent', {get: () => 'iPhone'});"
        )
        show(page, shared)
        expect(page.locator(".notify-hint")).to_contain_text("Add to Home Screen")

    with shared.page(link=link(shared, "viewer")) as (page, _):
        show(page, shared)
        expect(switch(page, "Asked a question")).to_be_visible()
        expect(switch(page, "New device paired")).to_have_count(0)


def test_a_question_reaches_the_phone_and_leads_to_the_agent(
    agent: tuple[str, str],  # noqa: F811
    push: FakePush,
) -> None:
    ref, _folder = agent
    device = Browser(push, "real")
    with web.ServerProcess(env={"ACTL_PUSH_LOOPBACK": "1"}) as server:
        with browser.browser_page(viewport=browser.PHONE) as page:
            watch = browser.watch_console(page)
            device.install(page)
            browser.paired_page(server, page)
            page.goto(f"{server.url}app/notifications")
            page.get_by_role("button", name="Turn on for this device").click()
            expect(page.locator(".notify-state")).to_have_text("On for this device.")
            focused(page, False)
            post(page, f"/api/agents/{ref}/send", {"text": "/ask Deploy now?|Yes|No"})
            note = until(device.received, 20.0)[0]
            assert note["title"].endswith("asked a question") and "Deploy" not in json.dumps(note)

            sw = worker(page)
            started = time.monotonic()
            sw.on("close", lambda _: print("worker closed", time.monotonic() - started))
            page.context.on("serviceworker", lambda w: print("new worker", w.url))
            sw.evaluate(
                """() => { self.__shown = []; self.__matchAll = self.clients.matchAll;
                  self.clients.matchAll = async () => [];
                  self.registration.showNotification = async (title, options) => {
                    self.__shown.push({title, options}); }; }"""
            )
            sw.evaluate(
                """async (text) => { const event = new Event('push'); let done;
                  Object.assign(event, {data: {text: () => text},
                                        waitUntil: (p) => { done = p; }});
                  self.dispatchEvent(event); await done; }""",
                json.dumps({**note, "v": 1}),
            )
            shown = sw.evaluate("self.__shown")
            assert len(shown) == 1 and shown[0]["title"] == note["title"]
            assert sw.evaluate("self.__badges") == [1]
            options = shown[0]["options"]
            assert [a["action"] for a in options["actions"]] == ["open", "reply"]
            sw.evaluate("() => { self.clients.matchAll = self.__matchAll.bind(self.clients); }")
            focused(page, True)
            click(sw, options["data"])
            page.wait_for_url(f"**/app/agents/{ref}")
            expect(page.locator(".chat")).to_contain_text("Deploy now?")
        browser.assert_clean(watch)
