from types import SimpleNamespace

import pytest

from agentctl_core.auth.setup import setup_cookie_name
from agentctl_core.kernel.contrib import Policy
from agentctl_core.testing.web import exchange, signed_in
from agentctl_core.web.pipeline import csrf, session


def test_a_known_cookie_gives_the_device() -> None:
    ex = exchange()
    ex.origin = "http://127.0.0.1:8790"
    token = signed_in(ex)
    assert session.stage(ex) is None
    assert ex.device.name == "test" and ex.token == token


def test_no_session_is_401_for_the_api_and_a_redirect_for_pages() -> None:
    api = session.stage(exchange(path="/api/fleet"))
    assert api.status == 401 and b'"auth"' in api.body
    page = session.stage(exchange(path="/app/agents"))
    assert (page.status, page.headers["location"]) == (302, "/login")
    assert session.stage(exchange("POST", path="/app/x")).status == 401


def test_a_wrong_cookie_is_no_session() -> None:
    ex = exchange(headers={"cookie": "actl_0123456789ab=nonsense; other=1"})
    assert session.stage(ex).status == 401
    assert ex.token is None


def test_a_public_route_needs_none_but_still_knows_the_device() -> None:
    public = Policy(role="public")
    assert session.stage(exchange(policy=public)) is None
    ex = exchange(policy=public)
    signed_in(ex)
    assert session.stage(ex) is None and ex.device is not None


def test_a_secure_origin_uses_the_host_prefixed_cookie() -> None:
    ex = exchange()
    ex.origin = "https://agents.example.com"
    signed_in(ex)  # the plain name
    assert session.stage(ex).status == 401


class _Setup:
    """What the stage uses of auth.setup.SetupState."""

    def __init__(self, state: str = "paired") -> None:
        self.state = state

    def lookup(self, token: str):
        device = SimpleNamespace(id="setup", role="owner", name="test")
        return device if token == "good" else None


def _setup(path: str, policy: Policy, cookie: str, state: str = "paired"):
    ex = exchange("POST", path=path, policy=policy, headers={"cookie": cookie} if cookie else {})
    ex.origin = "http://127.0.0.1:8790"
    ex.app.auth.setup = _Setup(state)
    return ex


@pytest.mark.parametrize("state", ["waiting", "paired", "expired", "aborted"])
def test_in_setup_mode_only_the_marked_routes_answer(state: str) -> None:
    for role in ("public", "viewer", "owner"):
        refused = session.stage(_setup("/api/fleet", Policy(role=role), "", state))
        assert refused.status == 503 and b'"setup"' in refused.body
    assert session.stage(_setup("/login/state", Policy(role="public", setup_ok=True), "")) is None


def test_setup_reads_only_the_setup_cookie() -> None:
    marked = Policy(setup_ok=True)
    name = setup_cookie_name("0123456789ab", False)
    ex = _setup("/api/login/password/enrol", marked, f"{name}=good")
    assert session.stage(ex) is None
    assert (ex.device.id, ex.token) == ("setup", "good")
    ex = _setup("/api/login/password/enrol", marked, f"{name}=bad")
    assert session.stage(ex).status == 401 and ex.token is None
    # an ordinary owner device counts for nothing while the server is being set up
    ex = _setup("/api/login/password/enrol", marked, "")
    signed_in(ex)
    assert session.stage(ex).status == 401 and ex.device is None
    ex = _setup("/login/state", Policy(role="public", setup_ok=True), "")
    signed_in(ex)
    assert session.stage(ex) is None and ex.device is None


def test_the_setup_cookie_counts_for_nothing_outside_setup() -> None:
    name = setup_cookie_name("0123456789ab", False)
    ex = _setup("/api/login/password/enrol", Policy(setup_ok=True), f"{name}=good", "done")
    assert session.stage(ex).status == 401
    ex = _setup("/api/fleet", Policy(), "", "done")
    signed_in(ex)
    assert session.stage(ex) is None and ex.device.name == "test"
    ex = exchange(headers={"cookie": f"{name}=good"})
    ex.origin = "http://127.0.0.1:8790"
    assert session.stage(ex).status == 401


def test_over_https_the_setup_cookie_has_the_host_prefix() -> None:
    marked = Policy(setup_ok=True)
    ex = _setup("/x", marked, "actl_setup_0123456789ab=good")
    ex.origin = "https://agents.example.com"
    assert session.stage(ex).status == 401
    ex = _setup("/x", marked, "__Host-actl_setup_0123456789ab=good")
    ex.origin = "https://agents.example.com"
    assert session.stage(ex) is None


def test_the_setup_device_needs_the_origin_but_no_token() -> None:
    name = setup_cookie_name("0123456789ab", False)
    ex = _setup("/api/login/password/enrol", Policy(setup_ok=True), f"{name}=good")
    assert session.stage(ex) is None
    ex.headers["origin"] = ex.origin
    assert csrf.stage(ex) is None
    ex.headers["origin"] = "http://127.0.0.1:1"
    assert csrf.stage(ex).status == 403
