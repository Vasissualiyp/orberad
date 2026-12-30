from __future__ import annotations

import hmac
import json
import stat
import threading

import pytest

from agentctl_core.auth.pairing import MAX_FAILS, Pairing, link
from agentctl_core.auth.types import PAIR_ALPHABET
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths

WRONG = "22222222"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


@pytest.fixture
def pairing(paths: Paths, clock: FakeClock) -> Pairing:
    return Pairing(paths, clock=clock)


def lock(pairing: Pairing) -> None:
    """Fill the failures up; they count while a code is waiting."""
    if not pairing.status()["locked"]:
        pairing.create()
    for _ in range(MAX_FAILS):
        assert pairing.redeem(WRONG) is None


def test_code_shape_and_single_use(pairing, clock) -> None:
    code = pairing.create(name="phone", role="viewer", by="0a0b0c0d")
    assert len(code.code) == 8 and set(code.code) <= set(PAIR_ALPHABET)
    assert code.expires_at == clock.now() + 300
    grant = pairing.redeem(code.code)
    assert (grant.name, grant.role, grant.by) == ("phone", "viewer", "0a0b0c0d")
    assert pairing.redeem(code.code) is None


def test_normalisation(pairing) -> None:
    code = pairing.create().code
    typed = f" {code[:4].lower()} - {code[4:].lower()}\n"
    assert pairing.redeem(typed)


@pytest.mark.parametrize("bad", ["", "ABC", "A" * 9, "A" * 10_000, None, 12345678])
def test_malformed(pairing, bad) -> None:
    pairing.create()
    assert pairing.redeem(bad) is None


def test_bad_role(pairing) -> None:
    with pytest.raises(Refused):
        pairing.create(role="admin")


def test_expiry_and_purge(pairing, paths, clock) -> None:
    code = pairing.create().code
    clock.advance(300)
    assert pairing.status()["outstanding"] == 0
    assert json.loads((paths.auth_dir / "pairing.json").read_text())["codes"] == {}
    assert pairing.redeem(code) is None


def test_lock_after_max_failures(pairing, clock) -> None:
    code = pairing.create().code
    lock(pairing)
    status = pairing.status()
    assert status == {
        "locked": True,
        "until": clock.now() + 900,
        "outstanding": 0,
        "fails": MAX_FAILS,
    }
    assert pairing.redeem(code) is None
    with pytest.raises(Refused) as refused:
        pairing.create()
    assert refused.value.code == "busy"
    clock.advance(900)
    assert pairing.status() == {"locked": False, "until": None, "outstanding": 0, "fails": 0}
    assert pairing.redeem(pairing.create().code)


def test_tries_while_locked_do_not_extend_it(pairing, clock) -> None:
    lock(pairing)
    until = pairing.status()["until"]
    clock.advance(100)
    lock(pairing)
    assert pairing.status()["until"] == until


def test_lock_holds_in_another_process(pairing, paths, clock) -> None:
    lock(pairing)
    assert Pairing(paths, clock=clock).status()["locked"]


def test_unlock(pairing) -> None:
    lock(pairing)
    pairing.unlock()
    assert pairing.redeem(pairing.create().code)


def test_success_clears_failures(pairing) -> None:
    for _ in range(3):
        code = pairing.create().code
        for _ in range(4):
            pairing.redeem(WRONG)
        assert pairing.redeem(code)
    assert pairing.status()["fails"] == 0


def test_creating_does_not_clear_failures(pairing) -> None:
    pairing.create()
    for _ in range(MAX_FAILS - 1):
        pairing.redeem(WRONG)
    pairing.create()
    assert pairing.status()["fails"] == MAX_FAILS - 1
    pairing.redeem(WRONG)
    assert pairing.status()["locked"]


def test_old_failures_do_not_count(pairing, clock) -> None:
    pairing.create()
    for _ in range(MAX_FAILS - 1):
        pairing.redeem(WRONG)
    clock.advance(301)
    pairing.create()
    pairing.redeem(WRONG)
    assert pairing.status() == {"locked": False, "until": None, "outstanding": 1, "fails": 1}


def test_the_limit_is_a_hundred() -> None:
    assert MAX_FAILS == 100


def test_wrong_codes_while_no_code_waits_are_not_counted(pairing, clock) -> None:
    for _ in range(MAX_FAILS + 5):
        assert pairing.redeem(WRONG) is None
    assert pairing.status() == {"locked": False, "until": None, "outstanding": 0, "fails": 0}
    assert pairing.redeem(pairing.create().code)
    pairing.create()
    clock.advance(300)  # the only code ran out
    pairing.redeem(WRONG)
    assert pairing.status()["fails"] == 0


def test_the_right_code_works_after_99_wrong(pairing) -> None:
    code = pairing.create().code
    for _ in range(MAX_FAILS - 1):
        assert pairing.redeem(WRONG) is None
    assert pairing.redeem(code)


def test_limit(pairing, clock) -> None:
    for _ in range(5):
        pairing.create(limit=5)
    with pytest.raises(Refused) as refused:
        pairing.create(limit=5)
    assert refused.value.code == "busy"
    pairing.create()
    clock.advance(301)
    pairing.create(limit=5)


def test_code_is_never_written(pairing, paths) -> None:
    codes = [pairing.create().code for _ in range(3)]
    pairing.redeem(codes[0])
    pairing.redeem(WRONG)
    written = "".join(p.read_text() for p in paths.state_dir.rglob("*") if p.is_file())
    assert written and not any(code in written for code in codes)
    for name in ("pairing.json", "locks.json"):
        assert stat.S_IMODE((paths.auth_dir / name).stat().st_mode) == 0o600


def test_every_pending_hash_is_compared(pairing, monkeypatch) -> None:
    codes = [pairing.create().code for _ in range(4)]
    calls = []
    real = hmac.compare_digest

    def counting(a, b):
        calls.append(1)
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", counting)
    for attempt in (codes[0], WRONG, "x"):
        calls.clear()
        outstanding = pairing.status()["outstanding"]
        pairing.redeem(attempt)
        assert len(calls) == outstanding


def test_a_code_is_redeemed_once_under_contention(paths, clock) -> None:
    code = Pairing(paths, clock=clock).create().code
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(Pairing(paths, clock=clock).redeem(code)))
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(results) == 4 and len([r for r in results if r]) == 1


def test_link() -> None:
    assert link("https://box1.example.com/", "ABCD2345") == (
        "https://box1.example.com/login#pair=ABCD2345"
    )


def test_a_clock_set_back_does_not_stretch_a_code() -> None:
    clock = FakeClock()
    found = Pairing(Paths.from_env(), clock=clock)
    code = found.create().code
    clock._now -= 86400
    assert found.redeem(code) is None
