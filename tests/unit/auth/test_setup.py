"""Setup mode: one code, one browser, a time limit and a limit of tries."""

from __future__ import annotations

import re
import threading

import pytest

from agentctl_core.auth import pairing
from agentctl_core.auth.setup import SetupState, setup_cookie_name
from agentctl_core.auth.types import PAIR_ALPHABET
from agentctl_core.kernel.clock import FakeClock


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def new(clock: FakeClock) -> SetupState:
    return SetupState(clock=clock, allowed=("passkey", "password"), totp_required=True)


def test_the_code_and_the_state(clock: FakeClock) -> None:
    found = new(clock)
    assert re.fullmatch(f"[{PAIR_ALPHABET}]{{4}}-[{PAIR_ALPHABET}]{{4}}", found.code)
    assert found.state == "waiting" and found.until == clock.now() + 900
    assert found.allowed == ("passkey", "password") and found.totp_required
    assert new(clock).code != found.code


def test_the_code_works_once_and_gives_the_one_device(clock: FakeClock) -> None:
    found = new(clock)
    typed = f"  {found.code.replace('-', ' ').lower()} "
    token = found.redeem(typed, name="  my\nphone  ")
    assert token and len(token) >= 40 and found.state == "paired"
    device = found.lookup(token)
    assert device is not None
    assert (device.id, device.role, device.method, device.name) == (
        "setup",
        "owner",
        "setup",
        "my phone",
    )
    assert device.created == device.last_seen < device.expires_at
    assert found.redeem(found.code) is None  # a second browser
    assert found.lookup(token + "x") is None and found.lookup("") is None
    assert found.lookup(token) is not None


def test_a_device_without_a_name(clock: FakeClock) -> None:
    found = new(clock)
    token = found.redeem(found.code)
    assert found.lookup(token).name == "device"


@pytest.mark.parametrize("code", ["", "AAAA-AAAA", "x" * 1000, "\ud800", "ä" * 8])
def test_wrong_codes(clock: FakeClock, code: str) -> None:
    found = new(clock)
    assert found.redeem(code) is None and found.state == "waiting"
    assert found.lookup(code) is None


def test_the_last_allowed_try_works(clock: FakeClock) -> None:
    found = new(clock)
    for _ in range(pairing.MAX_FAILS - 1):
        assert found.redeem("AAAA-AAAA") is None
    assert found.redeem(found.code) and found.state == "paired"


def test_too_many_wrong_codes_end_it(clock: FakeClock) -> None:
    found = new(clock)
    for _ in range(pairing.MAX_FAILS):
        assert found.redeem("AAAA-AAAA") is None
    assert found.state == "aborted" and found.redeem(found.code) is None
    assert found.tick() == "aborted"


def test_wrong_codes_count_after_pairing_too(clock: FakeClock, monkeypatch) -> None:
    monkeypatch.setattr(pairing, "MAX_FAILS", 3)
    found = new(clock)
    token = found.redeem(found.code)
    for _ in range(3):
        found.redeem("AAAA-AAAA")
    assert found.state == "aborted" and found.lookup(token) is None


def test_it_ends_after_the_time_limit(clock: FakeClock) -> None:
    waiting, paired = new(clock), new(clock)
    token = paired.redeem(paired.code)
    clock.advance(899.9)
    assert waiting.tick() == "waiting" and paired.lookup(token) is not None
    clock.advance(0.1)
    assert waiting.redeem(waiting.code) is None and waiting.state == "expired"
    assert paired.lookup(token) is None and paired.tick() == "expired"


def test_finishing_drops_the_token(clock: FakeClock) -> None:
    found = new(clock)
    found.finish()
    assert found.state == "waiting"  # nothing to finish before a browser paired
    token = found.redeem(found.code)
    found.finish()
    assert found.state == "done" and found.lookup(token) is None
    clock.advance(10_000)
    assert found.tick() == "done"
    assert found.redeem(found.code) is None


def test_many_browsers_at_once_give_one_token(clock: FakeClock) -> None:
    found = new(clock)
    tokens: list[str | None] = []
    start = threading.Barrier(16)

    def attempt() -> None:
        start.wait()
        tokens.append(found.redeem(found.code))

    threads = [threading.Thread(target=attempt) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len([t for t in tokens if t]) == 1


def test_the_cookie_name() -> None:
    assert setup_cookie_name("i", True) == "__Host-actl_setup_i"
    assert setup_cookie_name("i", False) == "actl_setup_i"


def test_a_clock_set_back_does_not_keep_setup_open(clock: FakeClock) -> None:
    setup = new(clock)
    clock._now -= 86400  # the wall clock jumps back a day; the time that passes does not
    clock._monotonic += 901
    assert setup.tick() == "expired"
