"""Pairing a browser."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.stepup import StepUp
from agentctl_core.kernel.paths import Paths
from agentctl_core.web.cmd import new_pairing
from agentctl_core.web.fixture import agent_refs

from .conftest import App, get, open_agent, pair_link

FAILED = "That code did not work. Codes last 5 minutes and work once."


@pytest.mark.parametrize("engine", ["chromium", "firefox", "webkit"])
def test_pairing_by_link_keeps_the_code_out_of_the_address_and_the_log(
    app: App, engine: str
) -> None:
    code = app.server.pair_link.partition("#pair=")[2]
    with app.page(engine, pair=False) as (page, _):
        page.goto(app.server.pair_link)
        page.wait_for_url(re.compile(r"/app/agents$"))
        page.locator(".card, .graph-svg [data-ref]").first.wait_for()
        assert "pair=" not in page.url
        # the back button does not lead to the code either
        history = page.evaluate("() => history.length")
        assert history <= 2
    # standard output holds the start line with the link; the log must not have the code
    assert code not in app.server.stderr
    assert code.replace("-", "") not in app.server.stderr


def test_a_used_and_a_wrong_code_get_the_same_words(app: App) -> None:
    with app.page(pair=False) as (page, watch):
        watch.allow(r"403")
        page.goto(app.url + "login")
        page.locator("#code").fill("abcdefgh")
        assert page.locator("#code").input_value() == "ABCD-EFGH"
        page.get_by_role("button", name="Pair").click()
        expect(page.locator(".login-error")).to_have_text(FAILED)
        assert page.url.endswith("/login")
    with app.page() as (page, _):
        pass
    with app.page(pair=False) as (page, watch):
        watch.allow(r"403")
        page.goto(app.server.pair_link)
        expect(page.locator(".login-error")).to_have_text(FAILED)
        assert "pair=" not in page.url


def test_the_device_name_comes_from_the_browser(app: App) -> None:
    with app.page(pair=False) as (page, _):
        page.goto(app.url + "login")
        expect(page.locator("#name")).to_have_value(re.compile(r"^Chrome on "))
        expect(page.locator("footer")).to_contain_text("AGPL")


def test_a_viewer_sees_no_value_of_the_config_file(app: App) -> None:
    viewer = pair_link(app, viewer=True)
    with app.page(link=viewer) as (page, _):
        values = get(page, "/api/settings")["values"]
        assert "core" not in values, values
        page.goto(f"{app.url}app/settings")
        row = page.locator('[data-owner="core"] [data-setting="web.session.idle_days"]')
        expect(row).to_contain_text("Set in the owner's config file")
        expect(row.locator("input")).to_have_count(0)


def test_a_viewer_can_look_and_cannot_write(app: App) -> None:
    viewer = pair_link(app, viewer=True)
    with app.page(link=viewer) as (page, _):
        open_agent(page, agent_refs()["marked"])
        expect(page.locator(".composer")).to_be_hidden()
        expect(page.get_by_role("button", name="Agent actions")).to_have_count(0)
        expect(page.locator(".turn").first).to_be_visible()
        # a link to a page it may not use says so, and asks the server nothing
        asked: list[str] = []
        page.on("request", lambda r: "/api/" in r.url and asked.append(r.url))
        page.goto(app.url + "app/new")
        expect(page.locator(".page:not([hidden]) .placeholder")).to_contain_text(
            "This device can only look: New agent is not for it."
        )
        expect(page.locator(".page:not([hidden]) form")).to_have_count(0)
        assert not [u for u in asked if "/api/sessions" in u or "/api/hosts" in u], asked


def test_a_page_without_a_session_goes_to_the_login(app: App) -> None:
    with app.page(pair=False) as (page, _):
        page.goto(app.url + "app/agents")
        page.wait_for_url(re.compile(r"/login$"))
        page.locator("#code").wait_for()


TABLET = "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1"


def localhost(url: str) -> str:
    """Passkeys are for a name, so the server is opened as localhost."""
    return url.replace("//127.0.0.1:", "//localhost:")


def virtual_authenticator(page) -> None:
    """A platform authenticator that always agrees and has verified its user."""
    session = page.context.new_cdp_session(page)
    session.send("WebAuthn.enable")
    options = {
        "protocol": "ctap2",
        "transport": "internal",
        "hasResidentKey": True,
        "hasUserVerification": True,
        "isUserVerified": True,
        "automaticPresenceSimulation": True,
    }
    session.send("WebAuthn.addVirtualAuthenticator", {"options": options})


# What `actl web pair`, `revoke --all` and `login code` do on the host, on this server's own
# temporary files. The commands themselves refuse to run inside an agent, where tests may run.


def host_paths(app: App) -> Paths:
    return Paths.from_env({"ACTL_HOME": app.env["ACTL_HOME"]})


def host_pair(app: App) -> str:
    made = new_pairing(Pairing(host_paths(app)), localhost(app.url), name="", role="owner")
    return made["link"]


def add_passkey(page, url: str, label: str) -> None:
    page.goto(url + "app/devices")
    page.get_by_role("button", name="Add a passkey").click()
    page.locator("#passkey-label").fill(label)
    page.get_by_role("button", name="Continue").click()
    row = page.locator("#passkeys .row").filter(has_text=label)
    expect(row).to_contain_text("Works here")


def sign_out_here(page) -> None:
    page.get_by_role("button", name="About").first.click()
    page.locator("dialog").get_by_role("button", name="Sign out").click()
    page.wait_for_url(re.compile(r"/login$"))


def test_a_passkey_signs_in_and_pairing_recovers(app: App) -> None:
    url = localhost(app.url)
    with app.page(link=localhost(app.server.pair_link)) as (page, watch):
        watch.allow(r"401")  # the signed-out browser learns it from its next request
        watch.allow(r"403")  # "confirm it is you"
        virtual_authenticator(page)
        add_passkey(page, url, "Laptop")

        sign_out_here(page)
        page.get_by_role("button", name="Sign in with a passkey").click()
        page.wait_for_url(re.compile(r"/app/agents$"))

        # a second browser pairs, and this one signs it out
        other = page.context.browser.new_context(user_agent=TABLET)
        second = other.new_page()
        second.goto(host_pair(app))
        second.wait_for_url(re.compile(r"/app/agents$"))
        page.goto(url + "app/devices")
        row = page.locator(".devices-card .row").filter(has_text="Safari on iPad")
        expect(row.first).to_be_visible()
        row.first.get_by_role("button", name="Sign out").click()
        page.locator("dialog").get_by_role("button", name="Sign out").click()
        expect(row.get_by_role("button", name="Sign out")).to_have_count(0)
        second.reload()
        second.wait_for_url(re.compile(r"/login$"))
        other.close()

        # every device gone: a code from the host brings the person back
        SessionStore(host_paths(app)).revoke_all(reason="revoked")
        page.goto(url + "app/agents")
        page.wait_for_url(re.compile(r"/login$"))
        page.goto(host_pair(app))
        page.wait_for_url(re.compile(r"/app/agents$"))

        # the passkey survived; once the fresh proof lapses, pairing another device asks again
        page.goto(url + "app/devices")
        page.get_by_role("button", name="Pair a device").wait_for()
        own = get(page, "/api/session")["device"]["id"]
        StepUp(host_paths(app)).forget(own)
        page.get_by_role("button", name="Pair a device").click()
        page.get_by_role("button", name="Create code").click()
        expect(page.locator("dialog").filter(has_text="Confirm it is you")).to_be_visible()
        page.get_by_role("button", name="Use a passkey").click()
        expect(page.locator(".pair-code")).to_have_text(re.compile(r"^\w{4}-\w{4}$"))
        expect(page.locator(".pair-result .qr")).to_be_visible()


def test_cancelling_the_confirmation_changes_nothing_and_says_nothing(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"403")
        page.goto(app.url + "app/devices")
        page.get_by_role("button", name="Pair a device").wait_for()
        own = get(page, "/api/session")["device"]["id"]
        StepUp(host_paths(app)).forget(own)
        page.get_by_role("button", name="Pair a device").click()
        page.get_by_role("button", name="Create code").click()
        asked = page.locator("dialog").filter(has_text="Confirm it is you")
        expect(asked.get_by_label("Code from the host")).to_be_visible()
        asked.get_by_role("button", name="Cancel").click()
        expect(asked).to_have_count(0)
        expect(page.locator(".toast")).to_have_count(0)
        expect(page.locator(".form-error:visible")).to_have_count(0)

        # a code from the host confirms
        page.get_by_role("button", name="Create code").click()
        code, _ = StepUp(host_paths(app)).new_code()
        page.locator("#confirm-code").fill(code)
        page.locator("dialog").get_by_role("button", name="Confirm").click()
        expect(page.locator(".pair-code")).to_be_visible()


def test_an_address_is_told_to_use_the_name(app: App) -> None:
    with app.page(pair=False) as (page, _):
        page.goto(app.url + "login")
        banner = page.locator(".login-banner")
        expect(banner).to_contain_text("Passkeys work only at a name, not an address.")
        expect(banner.get_by_role("link")).to_have_attribute("href", localhost(app.url) + "login")


def test_a_new_machine_is_told_how_to_confirm_itself(app: App) -> None:
    """The answers of a server behind Tailscale, which these tests cannot run."""
    sent = []
    method = {"id": "tailscale", "label": "Tailscale", "kind": "ambient", "ok": True, "auto": True}
    pair = {"id": "pair", "label": "Pairing code", "kind": "code", "ok": True, "reason": ""}

    def refuse(route) -> None:
        route.fulfill(
            status=403, json={"error": "confirm this machine once", "code": "new_machine"}
        )

    def take(route) -> None:
        sent.append(route.request.post_data_json)
        route.fulfill(status=403, json={"error": "not allowed", "code": "denied"})

    with app.page(pair=False) as (page, watch):
        watch.allow(r"403")
        state = {"methods": [pair, {**method, "reason": ""}], "setup": None, "insecure": False}
        page.route("**/login/state", lambda route: route.fulfill(json=state))
        page.route("**/login/tailscale/verify", refuse)
        page.route("**/login/pair", take)
        page.goto(app.url + "login")
        expect(page.locator(".login-banner")).to_contain_text("this machine is new here")
        expect(page.get_by_role("button", name="Continue with Tailscale")).to_have_count(0)
        page.locator("#code").fill("abcdefgh")
        page.get_by_role("button", name="Pair").click()
        expect(page.locator(".login-error")).to_have_text(FAILED)
        assert sent[0]["confirm_machine"] is True
        assert sent[0]["confirm_method"] == "tailscale"
        # after signing out nothing is tried by itself, and the button leads to the same place
        method["auto"] = state["methods"][1]["auto"] = False
        page.reload()
        page.get_by_role("button", name="Continue with Tailscale").click()
        expect(page.locator(".login-banner")).to_contain_text("this machine is new here")


def _ambient(name: str) -> dict:
    return {"id": name, "label": name.title(), "kind": "ambient", "ok": True, "auto": True}


def test_every_ambient_method_is_tried_and_the_one_that_knows_the_person_named(app: App) -> None:
    tried = []
    pair = {"id": "pair", "label": "Pairing code", "kind": "code", "ok": True, "reason": ""}
    methods = [pair, *map(_ambient, ("alpha", "beta", "gamma"))]
    state = {"methods": methods, "setup": None, "insecure": False}

    def answer(route) -> None:
        name = route.request.url.split("/")[-2]
        tried.append(name)
        code = "new_machine" if name == "beta" else "denied"
        route.fulfill(status=403, json={"error": "no", "code": code})

    with app.page(pair=False) as (page, watch):
        watch.allow(r"403")
        page.route("**/login/state", lambda route: route.fulfill(json=state))
        page.route("**/login/*/verify", answer)
        page.goto(app.url + "login")
        expect(page.locator(".login-banner")).to_contain_text("Beta knows you, but this machine")
        assert tried == ["alpha", "beta", "gamma"]
        expect(page.get_by_role("button", name="Continue with Beta")).to_have_count(0)
        expect(page.get_by_role("button", name="Continue with Alpha")).to_have_count(1)


def test_an_offered_method_has_a_button_that_says_why_it_refuses(app: App) -> None:
    tried = []
    offered = {**_ambient("alpha"), "auto": False, "offered": True}
    pair = {"id": "pair", "label": "Pairing code", "kind": "code", "ok": True, "reason": ""}
    state = {"methods": [pair, offered], "setup": None, "insecure": False}

    def refuse(route) -> None:
        tried.append(1)
        route.fulfill(status=403, json={"error": "not allowed", "code": "denied"})

    with app.page(pair=False) as (page, watch):
        watch.allow(r"403")
        page.route("**/login/state", lambda route: route.fulfill(json=state))
        page.route("**/login/alpha/verify", refuse)
        page.goto(app.url + "login")
        button = page.get_by_role("button", name="Continue with Alpha")
        expect(button).to_be_visible()
        assert tried == []
        button.click()
        expect(page.get_by_text("nobody is listed for this method yet")).to_be_visible()
