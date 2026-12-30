"""Setup mode: one browser adds the first sign-in method, and nothing else is open."""

from __future__ import annotations

import asyncio
import inspect
import json
import signal
import threading

import pytest

from agentctl_core.auth import csrf, pairing, runtime
from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.setup import SetupState, setup_cookie_name
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.testing.web import HttpSession, InProcessServer
from agentctl_core.web.routes.contrib import ApiRoutes

pytestmark = pytest.mark.integration

URL = "https://agents.example.com"
CONFIG = f'[web]\npublic_url = "{URL}"\n'
PASSWORD = "violet kettle harbour 7"


def serve(person, *argv: str, **env: str):
    return person.start("web", "serve", "--json", "--setup", "--port", "0", *argv, **env)


def test_a_real_server_in_setup_mode_tells_the_code_only_to_the_terminal(
    configure, person, state_text
) -> None:
    paths = configure(CONFIG)
    codes = []
    for _ in range(2):
        server = serve(person)
        line = json.loads(server.stdout.readline())
        found = line["setup"]
        assert line["pair"] is None and found["link"] == f"{URL}/login#setup={found['code']}"
        assert len(found["code"]) == 9 and found["until"]
        web = json.loads((paths.state_dir / "web.json").read_text())
        assert (web["exposure"], web["public_url"]) == ("public", URL)
        written = state_text()
        server.send_signal(signal.SIGTERM)
        _, errors = server.communicate(timeout=20)
        assert server.returncode == 0
        for where in (written, state_text(), errors):
            assert found["code"] not in where
            assert found["code"].replace("-", "") not in where
        assert "setup.start" in written
        codes.append(found["code"])
    assert codes[0] != codes[1]  # nothing of a setup survives


@pytest.mark.parametrize(
    "config",
    [
        '[[web.listen]]\naddress = "192.0.2.10:8790"\n',
        '[[web.listen]]\naddress = "0.0.0.0:8790"\n',
    ],
)
def test_setup_is_refused_where_others_can_reach_it(configure, person, config: str) -> None:
    configure(config)
    done = person.run("web", "serve", "--setup")
    assert done.returncode == 2 and "refusing to start" in done.stderr


def test_an_agent_cannot_start_setup(configure, person) -> None:
    paths = configure(CONFIG)
    done = person.run("web", "serve", "--setup", ACTL_AGENT="k1")
    assert done.returncode == 3 and "an agent cannot do this" in done.stderr
    assert not (paths.state_dir / "web.json").exists()


def test_a_server_that_has_a_method_starts_normally(configure, person, needs) -> None:
    from agentctl_core.auth.login import LoginService
    from agentctl_core.web import logincmd

    needs(logincmd.run, LoginService.enrolled)
    configure(CONFIG)
    person.add_password(PASSWORD)
    server = serve(person)
    assert "setup" not in json.loads(server.stdout.readline())
    server.send_signal(signal.SIGTERM)
    assert server.wait(20) == 0
    assert "Setup mode is not needed" in server.stderr.read()  # the person is told why


# -- in process ------------------------------------------------------------------------------------


class Setup:
    """A server in setup mode on a fake clock, with the watcher running."""

    def __init__(self) -> None:
        self.clock = FakeClock()
        self.server = InProcessServer(
            [Auth(), ApiRoutes()], settings={"web": {"public_url": URL}}, clock=self.clock
        )
        self.context = self.server.context
        self.state = SetupState(
            clock=self.clock, allowed=("passkey", "password"), totp_required=True
        )
        self.context.auth.setup = self.state
        self.ended: list = []
        self.over = threading.Event()
        self.server.call(self.watch)

    def watch(self) -> None:
        def end(*why) -> None:
            self.ended.append(why)
            self.over.set()

        self.task = asyncio.create_task(
            runtime.watch_setup(
                self.context.auth,
                self.context.login.enrolled,
                self.context.audit,
                end,
                every=0.01,
            )
        )

    def browser(self) -> HttpSession:
        """A browser that reached the server through its public name."""
        session = HttpSession(self.server.url)
        session.origin = URL
        return session

    def post(self, session: HttpSession, path: str, body: dict):
        return session.post(path, body, {"host": "agents.example.com"})

    def redeem(self, session: HttpSession):
        found = self.post(session, "/login/setup", {"code": self.state.code, "name": "phone"})
        if found.status == 200:
            name, _, token = found.headers["set-cookie"].partition(";")[0].partition("=")
            assert name == setup_cookie_name(self.context.instance, True)
            session.cookie, session.token = f"{name}={token}", token
        return found


@pytest.fixture
def setup():
    found = Setup()
    yield found
    found.server.stop()


def test_100_wrong_codes_stop_the_server(setup) -> None:
    for _ in range(pairing.MAX_FAILS - 1):
        assert setup.state.redeem("AAAA-AAAA") is None
    assert not setup.over.wait(0.1)
    setup.state.redeem("AAAA-AAAA")
    assert setup.over.wait(5) and setup.ended[0][0] == 3


def test_the_time_limit_stops_the_server(setup) -> None:
    setup.clock.advance(901)
    assert setup.over.wait(5)
    assert setup.ended == [(3, "setup mode ended after 15 minutes without a sign-in method")]


def _pipeline_knows_setup() -> None:
    from agentctl_core.web.pipeline import session

    if "setup" not in inspect.getsource(session):
        pytest.skip("the pipeline has no setup gate yet")


def test_only_setup_routes_answer(setup) -> None:
    _pipeline_knows_setup()
    browser = setup.browser()
    checked = 0
    for route in setup.context.points.items("core.routes"):
        if route.policy.setup_ok or "{path..." in route.path:
            continue
        path = route.path.replace("{", "").replace("}", "")
        found = browser.raw(
            route.method, path, b"{}", {"host": "agents.example.com", "origin": URL}
        )
        assert (found.status, found.json()["code"]) == (503, "setup"), (route.method, path)
        checked += 1
    assert checked > 20


def test_old_device_cookies_are_ignored(setup, needs) -> None:
    from agentctl_core.auth.login import LoginService
    from agentctl_core.auth.types import Identity

    _pipeline_knows_setup()
    token, _ = setup.context.sessions.issue(
        Identity("pair", "pair:x"), name="old", role="owner", method="pair"
    )
    old = setup.browser()
    name = f"__Host-actl_s_{setup.context.instance}"
    old.cookie, old.token = f"{name}={token}", token
    body = {"password": PASSWORD, "totp": "new"}
    found = setup.post(old, "/api/login/password/enrol/begin", body)
    assert found.status == 401
    needs(LoginService.enrol)


def test_one_browser_enrols_a_password_and_setup_ends(setup, needs, state_text) -> None:
    from agentctl_core.auth.login import LoginService
    from agentctl_core.auth.password import PasswordProvider
    from agentctl_core.web.routes import account
    from agentctl_core.web.routes import login as login_routes

    needs(
        LoginService.enrol,
        LoginService.enrolled,
        PasswordProvider.enrol,
        account.enrol,
        login_routes.setup_code,
    )
    _pipeline_knows_setup()
    from .conftest import totp_code

    first, second = setup.browser(), setup.browser()
    assert setup.redeem(first).status == 200
    assert setup.redeem(second).status == 403
    assert csrf.token_for(first.token)
    body = {"password": PASSWORD, "totp": "new"}
    begun = setup.post(first, "/api/login/password/enrol/begin", body)
    assert begun.status == 200, begun.body
    secret = begun.json()["secret"].replace(" ", "")
    done = setup.post(
        first, "/api/login/password/enrol", {"otp": totp_code(secret, setup.clock.now())}
    )
    assert done.status == 200, done.body
    assert setup.state.state == "done"
    deadline = 500
    while setup.context.auth.setup is not None and deadline:
        deadline -= 1
        threading.Event().wait(0.01)
    assert setup.context.auth.setup is None and not setup.ended
    assert first.get("/api/fleet", {"host": "agents.example.com"}).status == 401
    setup.clock.advance(30)
    otp = totp_code(secret, setup.clock.now())
    found = setup.post(
        setup.browser(), "/login/password/verify", {"password": PASSWORD, "otp": otp}
    )
    assert found.status == 200, found.body
    written = state_text()
    for secret_text in (PASSWORD, setup.state.code):
        assert secret_text not in written


def test_wrong_codes_through_the_route_are_rate_limited(setup, needs) -> None:
    from agentctl_core.web.routes import login as login_routes

    needs(login_routes.setup_code)
    _pipeline_knows_setup()
    browser = setup.browser()
    statuses = [
        setup.post(browser, "/login/setup", {"code": "AAAA-AAAA"}).status for _ in range(14)
    ]
    assert statuses[0] == 403 and 429 in statuses and setup.state.state == "waiting"
