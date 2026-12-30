import json
import re
import stat

import pytest

from agentctl_core.auth import stepup
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def _store(clock: FakeClock, window: float = 600.0) -> stepup.StepUp:
    paths = Paths.from_env()
    paths.ensure()
    return stepup.StepUp(paths, clock=clock, window=window)


def _file() -> dict:
    return json.loads((Paths.from_env().auth_dir / "stepup.json").read_text())


def test_a_proof_lasts_the_window_and_is_per_device(clock: FakeClock) -> None:
    proofs = _store(clock)
    assert proofs.fresh("aaaa0001") is None
    until = proofs.prove("aaaa0001", "passkey")
    assert until == clock.now() + 600
    assert proofs.fresh("aaaa0001") == until
    assert proofs.fresh("aaaa0002") is None
    clock.advance(599)
    assert proofs.fresh("aaaa0001") == until
    clock.advance(1)
    assert proofs.fresh("aaaa0001") is None


def test_forget_ends_a_proof_and_other_processes_see_it(clock: FakeClock) -> None:
    first, second = _store(clock), _store(clock)
    first.prove("aaaa0001", "pair")
    assert second.fresh("aaaa0001")
    second.forget("aaaa0001")
    second.forget("aaaa0001")
    assert first.fresh("aaaa0001") is None


@pytest.mark.parametrize("window", [0, -5, 59, float("nan")])
def test_the_window_is_at_least_a_minute(clock: FakeClock, window: float) -> None:
    assert _store(clock, window).prove("aaaa0001", "pair") == clock.now() + 60


def test_what_ran_out_is_dropped_on_every_write(clock: FakeClock) -> None:
    proofs = _store(clock)
    proofs.prove("old", "pair")
    proofs.new_code()
    clock.advance(601)
    proofs.prove("new", "pair")
    assert list(_file()["proofs"]) == ["new"]
    assert _file()["codes"] == {}


def test_the_file_is_private_and_holds_no_code(clock: FakeClock) -> None:
    code, _ = _store(clock).new_code()
    path = Paths.from_env().auth_dir / "stepup.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert code not in path.read_text() and code.replace("-", "") not in path.read_text()


def test_a_code_works_once_however_it_is_typed(clock: FakeClock) -> None:
    proofs = _store(clock)
    code, expires = proofs.new_code()
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", code)
    assert expires == clock.now() + 300
    assert proofs.redeem(f" {code.lower().replace('-', ' ')} ") is True
    assert proofs.redeem(code) is False


def test_a_code_runs_out(clock: FakeClock) -> None:
    proofs = _store(clock)
    code, _ = proofs.new_code()
    clock.advance(300)
    assert proofs.redeem(code) is False


@pytest.mark.parametrize("wrong", ["", "ABCD-EFGH", "x" * 65, "ABCD", None, 12345678])
def test_anything_else_is_refused(clock: FakeClock, wrong: object) -> None:
    proofs = _store(clock)
    proofs.new_code()
    assert proofs.redeem(wrong) is False  # type: ignore[arg-type]


def test_at_most_three_codes_wait(clock: FakeClock) -> None:
    proofs = _store(clock)
    codes = [proofs.new_code()[0] for _ in range(3)]
    with pytest.raises(Refused) as refused:
        proofs.new_code()
    assert refused.value.code == "busy"
    assert proofs.redeem(codes[0])
    proofs.new_code()


def test_five_wrong_codes_drop_every_code_and_lock(clock: FakeClock) -> None:
    proofs = _store(clock)
    code, _ = proofs.new_code()
    for _ in range(5):
        assert proofs.redeem("AAAA-AAAA") is False
    assert proofs.redeem(code) is False
    assert _file()["codes"] == {}
    with pytest.raises(Refused):
        proofs.new_code()
    clock.advance(899)
    with pytest.raises(Refused):
        proofs.new_code()
    clock.advance(1)
    code, _ = proofs.new_code()
    assert proofs.redeem("AAAA-AAAA") is False  # a fresh count after the lock
    assert proofs.redeem(code) is True


def test_four_wrong_codes_do_not_lock_and_old_failures_are_forgotten(clock: FakeClock) -> None:
    proofs = _store(clock)
    code, _ = proofs.new_code()
    for _ in range(4):
        proofs.redeem("AAAA-AAAA")
    assert proofs.redeem(code)
    for _ in range(4):
        proofs.redeem("AAAA-AAAA")
    clock.advance(301)
    proofs.redeem("AAAA-AAAA")
    assert _file()["locked_until"] is None


def test_a_damaged_file_proves_nothing(clock: FakeClock) -> None:
    proofs = _store(clock)
    proofs.prove("aaaa0001", "pair")
    path = Paths.from_env().auth_dir / "stepup.json"
    for text in ("not json", '{"proofs": [1], "codes": 2, "fails": "x", "locked_until": "y"}'):
        path.write_text(text)
        assert proofs.fresh("aaaa0001") is None
        assert proofs.redeem("AAAA-AAAA") is False


def test_a_clock_set_back_does_not_stretch_proofs_or_codes(clock: FakeClock) -> None:
    store = _store(clock)
    store.prove("d1", "passkey")
    code, _ = store.new_code()
    clock._now -= 86400  # what was made now looks a day younger than it may be
    assert store.fresh("d1") is None
    assert store.redeem(code) is False
