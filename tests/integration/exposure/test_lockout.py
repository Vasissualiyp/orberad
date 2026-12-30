"""The delays after wrong passwords, through a running server: they hold back passwords and
nothing else, and nothing is hashed while a client waits."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator

import pytest

from agentctl_core.auth import password as password_module
from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.password import PasswordProvider
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.web import HttpSession, InProcessServer, pair
from agentctl_core.web.routes.contrib import ApiRoutes

GOOD = "violet kettle harbour 7"
WRONG = "amber lantern meadow 9"


class World:
    def __init__(self, server: InProcessServer, clock: FakeClock, hashed: list[str]) -> None:
        self.server, self.clock, self.hashed = server, clock, hashed
        self.url = f"http://localhost:{server.port}/"

    def guess(self, word: str) -> tuple[int, int]:
        """(status, Retry-After or 0) of one password sign-in from a fresh browser."""
        found = HttpSession(self.url).post("/login/password/verify", {"password": word})
        return found.status, int(found.headers.get("retry-after", 0))

    def paired(self) -> HttpSession:
        return pair(self.url, self.server.pair_link())


@pytest.fixture
def world(monkeypatch) -> Iterator[World]:
    hashed: list[str] = []

    def cheap(word: str, salt: bytes) -> bytes:
        hashed.append(word)
        return hashlib.sha256(salt + word.encode()).digest()

    monkeypatch.setattr(password_module, "_derive", cheap)
    paths = Paths.from_env()
    paths.ensure()
    PasswordProvider(paths).set_password(GOOD, totp="off")
    Identities(paths).add("password", "owner", label="Password", by="cli")
    clock = FakeClock()
    with InProcessServer([ApiRoutes(), Auth()], clock=clock) as server:
        hashed.clear()
        yield World(server, clock, hashed)


def _lock(world: World) -> None:
    for _ in range(5):
        assert world.guess(WRONG)[0] == 403
        world.clock.advance(5)  # refills the request rates, not the delay


def test_the_right_password_waits_too_and_nothing_is_hashed(world: World) -> None:
    _lock(world)
    world.hashed.clear()
    status, wait = world.guess(GOOD)
    assert status == 429 and 0 < wait <= 30
    assert world.guess(WRONG)[0] == 429
    assert world.hashed == []
    world.clock.advance(wait)
    assert world.guess(GOOD)[0] == 200
    assert world.hashed == [GOOD]


def test_the_wait_grows(world: World) -> None:
    _lock(world)
    world.clock.advance(30)
    assert world.guess(WRONG)[0] == 403
    status, wait = world.guess(GOOD)
    assert status == 429 and 55 <= wait <= 60


def test_pairing_still_works_while_passwords_wait(world: World) -> None:
    _lock(world)
    assert world.guess(GOOD)[0] == 429
    assert world.paired().get("/api/devices").status == 200


def test_a_passkey_still_works_while_passwords_wait(world: World) -> None:
    from .softauthn import Authenticator

    owner, device = world.paired(), Authenticator()
    started = owner.post("/api/login/passkey/enrol/begin", {"label": "Laptop"})
    assert started.status == 200, started.body
    options = started.json()
    credential = device.create(options, world.url.rstrip("/"))
    done = owner.post(
        "/api/login/passkey/enrol", {"attempt": options["attempt"], "credential": credential}
    )
    assert done.status == 200, done.body

    _lock(world)
    assert world.guess(GOOD)[0] == 429
    browser = HttpSession(world.url)
    started = browser.post("/login/passkey/begin", {})
    assert started.status == 200, started.body
    options = started.json()
    credential = device.get(options, world.url.rstrip("/"))
    found = browser.post(
        "/login/passkey/verify", {"attempt": options["attempt"], "credential": credential}
    )
    assert found.status == 200, found.body


def test_a_step_up_by_password_is_delayed_like_a_login(world: World) -> None:
    owner = world.paired()
    _lock(world)
    found = owner.post("/api/login/step-up", {"method": "password", "password": GOOD})
    assert found.status == 429 and int(found.headers["retry-after"]) > 0
