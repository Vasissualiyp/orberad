"""The devices page and the login page, wide and narrow, light and dark, with something of every
kind on them: a passkey, a password, a second device, a blocked one."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from playwright.sync_api import expect

from agentctl_core.auth import totp
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.password import PasswordProvider
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.stepup import StepUp
from agentctl_core.auth.types import Identity
from agentctl_core.kernel.clock import SystemClock
from agentctl_core.testing import browser
from agentctl_core.web.cmd import new_pairing

from .conftest import App, get
from .test_a11y import _CONTRAST, audit
from .test_login import add_passkey, host_paths, localhost, virtual_authenticator

SIZES = [(browser.DESKTOP, 32), (browser.PHONE, 44)]
TEXT = (
    "h2, h3, h4, p, strong, label, .row-facts, .chip, .muted, .btn, button, summary, "
    ".login-hint, .login-banner"
)
OVERFLOW = "() => document.documentElement.scrollWidth - window.innerWidth"


def look(page, smallest: int, shot: Path) -> None:
    page.screenshot(path=shot, full_page=True)
    assert page.evaluate(OVERFLOW) <= 0
    audit(page, smallest)
    faint = [r for r in page.evaluate(_CONTRAST, TEXT) if r["text"] and r["ratio"] < 4.5]
    assert faint == []


def furnish(app: App, page) -> None:
    paths = host_paths(app)
    PasswordProvider(paths, SystemClock()).set_password("a long enough password", totp="off")
    identities = Identities(paths)
    identities.add("password", "owner")
    identities.add("tailscale", "1234", label="alice@example.com")
    identities.block("tailscale", "nExample1")
    phone = Identity("tailscale", "1234", device_hint="nExample2", label="alice on phone")
    identities.remember(phone, by="pair")
    virtual_authenticator(page)
    add_passkey(page, localhost(app.url), "Laptop")


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(("size", "smallest"), SIZES, ids=["desktop", "phone"])
def test_both_pages_fit_and_can_be_read(
    app: App, tmp_path: Path, size, smallest: int, theme: str
) -> None:
    url = localhost(app.url)
    link = localhost(app.server.pair_link)
    with app.page(size=size, theme=theme, link=link) as (page, _):
        furnish(app, page)
        page.goto(url + "app/devices")
        expect(page.locator("#passkeys .row")).to_have_count(1)
        expect(page.get_by_text("alice@example.com")).to_be_visible()
        look(page, smallest, tmp_path / "devices.png")

        stranger = page.context.browser.new_context(**size, color_scheme=theme)
        login = stranger.new_page()
        watch = browser.watch_console(login)
        login.goto(url + "login")
        expect(login.get_by_role("button", name="Sign in with a passkey")).to_be_visible()
        look(login, smallest, tmp_path / "login.png")
        # with everything open the card is taller than a short screen: the page scrolls as one
        login.locator("details summary").click()
        assert login.evaluate("() => document.body.scrollHeight - document.body.clientHeight") <= 0
        look(login, smallest, tmp_path / "login-open.png")
        browser.assert_clean(watch)
        stranger.close()


TAILSCALE = ({"id": "tailscale", "label": "Tailscale"}, "actl web login add tailscale --me")
PLUGIN = (
    {"id": "sso", "label": "Example SSO"},
    "actl web login add identity sso <subject>",
)


@pytest.mark.parametrize(
    "ways", [[TAILSCALE], [PLUGIN], [TAILSCALE, PLUGIN], []], ids=["ts", "plugin", "both", "none"]
)
def test_identities_are_offered_for_the_methods_that_are_there(app: App, ways) -> None:
    def answer(route) -> None:
        real = route.fetch()
        data = {**real.json(), "identity_methods": [w for w, _ in ways], "identities": []}
        route.fulfill(response=real, json=data)

    with app.page(link=app.server.pair_link) as (page, _):
        page.route("**/api/login", answer)
        page.goto(app.url + "app/devices")
        expect(page.locator("#password-part")).to_be_visible()
        part = page.locator("#identities")
        if not ways:
            expect(part).to_have_count(0)
            return
        expect(part.locator("h4")).to_have_text("Identities")
        expect(part.locator("code")).to_have_text([command for _, command in ways])
        # no article before a name, and nothing glued to the command
        expect(part.locator("p.hint")).to_have_text(
            [
                f"To add an identity of {way['label']}, run on the host: {command}"
                for way, command in ways
            ]
        )


def test_a_device_that_can_only_look_is_told_so_and_no_more(app: App) -> None:
    made = new_pairing(Pairing(host_paths(app)), app.url.rstrip("/"), name="", role="viewer")
    with app.page(link=made["link"]) as (page, watch):
        watch.allow(r"403")
        page.goto(app.url + "app/devices")
        expect(page.locator(".devices-page")).to_have_text(
            "Devices and sign-inThis device can view only. "
            "Use a device with full access to manage sign-in."
        )


def _leave(page, title: str, button: str) -> None:
    """The dialog titled `title` is open, has `button` 44 px high or more, and it closes it."""
    shown = page.locator("dialog").filter(has_text=title)
    leave = shown.get_by_role("button", name=button, exact=True)
    expect(leave).to_be_visible()
    assert leave.bounding_box()["height"] >= 44
    leave.click()
    expect(shown).to_have_count(0)


def test_every_dialog_has_a_button_out_of_it_on_a_phone(app: App) -> None:
    url = localhost(app.url)
    with app.page(size=browser.PHONE, link=localhost(app.server.pair_link)) as (page, _):
        virtual_authenticator(page)
        page.goto(url + "app/devices")
        page.get_by_role("button", name="Pair a device").click()
        _leave(page, "Pair a device", "Cancel")
        page.get_by_role("button", name="Pair a device").click()
        page.get_by_role("button", name="Create code").click()
        expect(page.locator(".pair-code")).to_be_visible()
        _leave(page, "Pair a device", "Close")

        page.get_by_role("button", name="Add a passkey").click()
        _leave(page, "Add a passkey", "Cancel")

        page.get_by_role("button", name="Set a password").click()
        _leave(page, "Set a password", "Cancel")
        page.get_by_role("button", name="Set a password").click()
        page.locator("#new-password").fill("a long enough password")
        page.locator("#repeat-password").fill("a long enough password")
        page.get_by_role("button", name="Continue").click()
        expect(page.locator("#app-code")).to_be_visible()
        _leave(page, "Set a password", "Cancel")

        secret = totp.new_secret()
        PasswordProvider(host_paths(app), SystemClock()).set_password(
            "a long enough password", totp=secret, otp=totp.at(secret, int(time.time() // 30))
        )
        page.reload()
        page.get_by_role("button", name="Change password").click()
        _leave(page, "Change password", "Cancel")

        page.get_by_role("button", name="Make new recovery codes").click()
        page.locator("dialog").get_by_role("button", name="Make new codes").click()
        codes = page.locator("dialog").filter(has_text="New recovery codes")
        leave = codes.get_by_role("button", name="Close", exact=True)
        assert leave.bounding_box()["height"] >= 44
        leave.click()  # the codes are not saved yet: it asks first, as Esc does
        page.locator("dialog").filter(has_text="Close anyway?").get_by_role(
            "button", name="Close", exact=True
        ).click()
        expect(page.locator("dialog")).to_have_count(0)


def test_a_confirmed_machine_can_be_forgotten(app: App) -> None:
    with app.page(link=localhost(app.server.pair_link)) as (page, _):
        furnish(app, page)
        page.goto(localhost(app.url) + "app/devices")
        machines = page.locator("#machines")
        expect(machines).to_contain_text("alice on phone")
        machines.get_by_role("button", name="Forget").click()
        page.locator("dialog").get_by_role("button", name="Forget").click()
        expect(machines).to_have_count(0)
    assert Identities(host_paths(app)).list()["machines"] == []


def test_signing_another_device_out_asks_who_is_there_but_the_notice_does_not(app: App) -> None:
    link = localhost(app.server.pair_link)
    with app.page(link=link) as (page, watch):
        watch.allow(r"403")
        furnish(app, page)
        StepUp(host_paths(app)).forget(get(page, "/api/session")["device"]["id"])
        sessions = SessionStore(host_paths(app))
        for name in ("tablet", "laptop"):
            identity = Identity("pair", f"pair:{name}")
            sessions.issue(identity, name=name, role="owner", method="pair")
        page.goto(localhost(app.url) + "app/devices")
        row = page.locator(".row").filter(has_text="tablet")
        row.get_by_role("button", name="Sign out").click()
        page.locator("dialog").get_by_role("button", name="Sign out").click()
        asks = page.locator("dialog").filter(has_text="Confirm it is you")
        asks.locator("#confirm-password").fill("a long enough password")
        asks.get_by_role("button", name="Confirm").first.click()
        expect(row.filter(has=page.get_by_role("button", name="Sign out"))).to_have_count(0)

        # the one new device that is left is named by the notice, whose button asks for no proof
        StepUp(host_paths(app)).forget(get(page, "/api/session")["device"]["id"])
        page.get_by_role("button", name="Sign it out").click()
        page.locator("dialog").get_by_role("button", name="Sign out").click()
        expect(page.locator("dialog")).to_have_count(0)
        expect(page.get_by_role("button", name="Sign it out")).to_have_count(0)
    assert [d.name for d in sessions.devices()] != [] and all(
        d.name not in ("tablet", "laptop") for d in sessions.devices()
    )


# what a plugin does: a step_up route through sdk.stepUp; what each call did is kept for the test
_PLUGIN_CALL = """async (times) => {
  const sdk = await import('@actl/sdk');
  window.runs = [];
  for (let n = 0; n < times; n += 1) {
    const run = { calls: 0, done: null };
    window.runs.push(run);
    sdk.stepUp(() => {
      run.calls += 1;
      const body = { provider: 'sample', device_hint: `hint${n}` };
      return sdk.api.post('/api/login/unblock', body);
    }).then(
      () => { run.done = 'ok'; },
      (error) => { run.done = error.code; },
    );
  }
}"""


def test_a_plugin_has_a_refused_call_repeated_after_one_proof(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"403")
        page.goto(app.url + "app/agents")
        page.locator(".card").first.wait_for()
        own = get(page, "/api/session")["device"]["id"]
        asked = page.locator("dialog").filter(has_text="Confirm it is you")

        def finished() -> list[dict]:
            page.wait_for_function("() => window.runs.every(run => run.done !== null)")
            return page.evaluate("() => window.runs")

        def refused_twice() -> None:
            StepUp(host_paths(app)).forget(own)
            page.evaluate(_PLUGIN_CALL, 2)
            expect(asked.get_by_label("Code from the host")).to_be_visible()
            page.wait_for_function("() => window.__inflight === 0")
            expect(asked).to_have_count(1)

        refused_twice()
        asked.get_by_role("button", name="Cancel").click()
        assert finished() == [{"calls": 1, "done": "step_up"}] * 2
        expect(asked).to_have_count(0)

        refused_twice()
        code, _ = StepUp(host_paths(app)).new_code()
        page.locator("#confirm-code").fill(code)
        asked.get_by_role("button", name="Confirm").click()
        assert finished() == [{"calls": 2, "done": "ok"}] * 2
        expect(asked).to_have_count(0)

        # fn is called twice at most, even when the second answer is a refusal again
        page.evaluate("""async () => {
          const sdk = await import('@actl/sdk');
          const run = { calls: 0, done: null };
          window.runs = [run];
          const refusal = { code: 'step_up', extra: { methods: ['code'] } };
          sdk.stepUp(() => { run.calls += 1; return Promise.reject(refusal); })
            .catch((error) => { run.done = error.code; });
        }""")
        code, _ = StepUp(host_paths(app)).new_code()
        page.locator("#confirm-code").fill(code)
        asked.get_by_role("button", name="Confirm").click()
        assert finished() == [{"calls": 2, "done": "step_up"}]


def test_core_and_a_plugin_share_one_dialog(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"403")
        page.goto(app.url + "app/devices")
        expect(page.locator("#password-part")).to_be_visible()
        StepUp(host_paths(app)).forget(get(page, "/api/session")["device"]["id"])
        page.evaluate(_PLUGIN_CALL, 1)
        asked = page.locator("dialog").filter(has_text="Confirm it is you")
        expect(asked).to_have_count(1)
        # core's own call, refused while the plugin's dialog is open
        page.evaluate("""async () => {
          const url = performance.getEntriesByType('resource')
            .map((entry) => entry.name).find((name) => name.endsWith('/login/stepup.js'));
          const { withStepUp } = await import(url);
          const sdk = await import('@actl/sdk');
          const run = { calls: 0, done: null };
          window.runs.push(run);
          withStepUp(() => {
            run.calls += 1;
            return sdk.api.post('/api/login/unblock', { provider: 'sample', device_hint: 'b' });
          }).then(() => { run.done = 'ok'; }, (error) => { run.done = error.code; });
        }""")
        page.wait_for_function("() => window.runs[1].calls === 1 && window.__inflight === 0")
        expect(asked).to_have_count(1)
        code, _ = StepUp(host_paths(app)).new_code()
        page.locator("#confirm-code").fill(code)
        asked.get_by_role("button", name="Confirm").click()
        page.wait_for_function("() => window.runs.every(run => run.done !== null)")
        assert page.evaluate("() => window.runs") == [{"calls": 2, "done": "ok"}] * 2
        expect(asked).to_have_count(0)


def test_the_dialog_is_loaded_at_the_first_refusal(app: App) -> None:
    with app.page(pair=False) as (page, watch):
        watch.allow(r"403")
        loaded: list[str] = []
        page.on("request", lambda request: loaded.append(request.url))
        browser.paired_page(app.server, page, None)
        page.goto(app.url + "app/agents")
        page.locator(".card").first.wait_for()
        page.wait_for_function("() => window.__inflight === 0")

        def dialog_code() -> list[str]:
            return [url for url in loaded if url.endswith("/login/stepup.js")]

        assert dialog_code() == []
        StepUp(host_paths(app)).forget(get(page, "/api/session")["device"]["id"])
        page.evaluate(_PLUGIN_CALL, 1)
        expect(page.locator("dialog").filter(has_text="Confirm it is you")).to_be_visible()
        assert len(dialog_code()) == 1
