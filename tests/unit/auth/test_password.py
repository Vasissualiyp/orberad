import base64
import hashlib
import json
import stat
import threading
from dataclasses import replace

import pytest

from agentctl_core.auth import password as module
from agentctl_core.auth import totp
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.password import PasswordProvider
from agentctl_core.auth.types import LoginContext, Subject
from agentctl_core.kernel.clock import FakeClock, SystemClock
from agentctl_core.kernel.errors import Denied, RateLimited, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.login_contract import LoginProviderContract

GOOD = "violet kettle harbour 7"
OTHER = "amber lantern meadow 9"
CTX = LoginContext(
    public_origin="https://agents.example.com",
    secure=True,
    rp_id="agents.example.com",
    listener="default",
    trust="none",
    client="192.0.2.7",
    exposure="local",
)
PUBLIC = replace(CTX, exposure="public")
PLAIN = replace(CTX, public_origin="http://192.0.2.10:8790", secure=False, rp_id="")
SUBJECT = Subject("password", "owner")


@pytest.fixture
def derived(monkeypatch) -> list[str]:
    """A cheap hash in place of scrypt; lists what was hashed."""
    seen: list[str] = []

    def cheap(word: str, salt: bytes) -> bytes:
        seen.append(word)
        return hashlib.sha256(salt + word.encode("utf-8", "surrogatepass")).digest()

    monkeypatch.setattr(module, "_derive", cheap)
    return seen


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def provider(derived, clock) -> PasswordProvider:
    return PasswordProvider(Paths.from_env(), clock)


def _login(provider, ctx=CTX, **body):
    return provider.verify(ctx, {"purpose": "login", **body})


def _stored() -> dict:
    return json.loads((Paths.from_env().auth_dir / "password.json").read_text())


def _with_totp(provider, clock) -> tuple[str, list[str]]:
    secret = totp.new_secret()
    done = provider.set_password(GOOD, totp=secret, otp=_code(secret, clock))
    clock.advance(90)
    return secret, done["recovery"]


def _code(secret: str, clock: FakeClock, offset: int = 0) -> str:
    return totp.at(secret, int(clock.now() // 30) + offset)


class TestContract(LoginProviderContract):
    @pytest.fixture
    def provider(self) -> PasswordProvider:
        return PasswordProvider(Paths.from_env())

    @pytest.fixture
    def valid_login(self, provider: PasswordProvider, ctx: LoginContext) -> dict:
        """With the authenticator code on, a sign-in can be given once."""
        secret = totp.new_secret()
        step = int(SystemClock().now() // totp.PERIOD)
        provider.set_password(GOOD, totp=secret, otp=totp.at(secret, step - 1))
        return {"purpose": "login", "password": GOOD, "otp": totp.at(secret, step)}


# -- the hash ------------------------------------------------------------------------------------


def test_the_real_hash_is_scrypt_at_the_stated_cost() -> None:
    provider = PasswordProvider(Paths.from_env())
    provider.set_password(GOOD, totp="off")
    kind, n, r, p, salt, key = _stored()["hash"].split("$")
    assert (kind, n, r, p) == ("scrypt", "17", "8", "1")
    assert len(base64.b64decode(salt)) == 16
    assert base64.b64decode(key) == hashlib.scrypt(
        GOOD.encode(),
        salt=base64.b64decode(salt),
        n=2**17,
        r=8,
        p=1,
        maxmem=160 * 1024 * 1024,
        dklen=32,
    )
    assert _login(provider, password=GOOD).amr == ("pwd",)


def test_the_file_is_private_and_holds_no_password(provider) -> None:
    provider.set_password(GOOD, totp="off")
    directory = Paths.from_env().auth_dir
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / "password.json").stat().st_mode) == 0o600
    assert GOOD not in (directory / "password.json").read_text()


def test_only_its_own_parameters_are_read(provider, derived) -> None:
    provider.set_password(GOOD, totp="off")
    path = Paths.from_env().auth_dir / "password.json"
    data = json.loads(path.read_text())
    data["hash"] = data["hash"].replace("scrypt$17$8$1$", "scrypt$1$8$1$")
    path.write_text(json.dumps(data))
    with pytest.raises(Denied):
        _login(provider, password=GOOD)


def test_without_a_password_the_same_work_is_done(provider, derived) -> None:
    with pytest.raises(Denied) as refused:
        _login(provider, password=GOOD)
    assert refused.value.code == "no_password" and derived == [GOOD]


# -- what may be a password ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("word", "why"),
    [
        ("elevenchars", "at least 12"),
        ("x" * 1025, "at most 1024"),
        ("x" * 100_000, "at most 1024"),
        ("password1234", "too easy"),
        ("PassWord1234", "too easy"),
        ("aaaaaaaaaaaa", "too easy"),
        ("            ", "too easy"),
        ("456789012345", "too easy"),
        ("987654321098", "too easy"),
        ("abcdefghijkl", "too easy"),
        ("zyxwvutsrqpo", "too easy"),
    ],
)
def test_passwords_that_are_refused(provider, word: str, why: str) -> None:
    with pytest.raises(Refused, match=why) as refused:
        provider.set_password(word, totp="off")
    assert refused.value.code == "bad_request" and not provider.state()["set"]


@pytest.mark.parametrize("word", ["twelve chars", "x" * 1023 + "y", "abcdefghijkm"])
def test_passwords_that_are_accepted(provider, word: str) -> None:
    provider.set_password(word, totp="off")
    assert _login(provider, password=word).subject == "owner"


def test_the_length_is_counted_after_nfkc(provider) -> None:
    wide = "".join(chr(0xFF41 + i) for i in range(12))  # full-width "abcdefghijkl"
    with pytest.raises(Refused, match="too easy"):
        provider.set_password(wide, totp="off")
    with pytest.raises(Refused, match="at least 12"):
        provider.set_password("é" * 11, totp="off")  # 22 code points, 11 after NFKC
    provider.set_password("ﬁ" * 5 + "xy", totp="off")  # 7 code points, 12 after


def test_both_spellings_of_a_password_work(provider) -> None:
    provider.set_password("café lantern meadow", totp="off")
    assert _login(provider, password="café lantern meadow")


def test_a_too_long_password_is_not_hashed(provider, derived) -> None:
    provider.set_password(GOOD, totp="off")
    derived.clear()
    for word in ("y" * 1025, "y" * 1_000_000):
        with pytest.raises(Denied) as refused:
            _login(provider, password=word)
        assert refused.value.code == "too_long"
    assert derived == []


@pytest.mark.parametrize("body", [{}, {"password": 5}, {"password": None}, {"password": [GOOD]}])
def test_malformed_bodies_are_denied(provider, body: dict) -> None:
    provider.set_password(GOOD, totp="off")
    with pytest.raises(Denied):
        _login(provider, **body)


def test_a_lone_surrogate_is_only_a_wrong_password(provider) -> None:
    provider.set_password(GOOD, totp="off")
    with pytest.raises(Denied):
        _login(provider, password="\ud800" * 12)


@pytest.mark.parametrize("purpose", [None, "enrol", "other"])
def test_a_verify_for_another_purpose_is_denied(provider, purpose) -> None:
    provider.set_password(GOOD, totp="off")
    with pytest.raises(Denied):
        provider.verify(CTX, {"purpose": purpose, "password": GOOD})


# -- availability --------------------------------------------------------------------------------


def test_availability(provider, clock) -> None:
    assert provider.available(CTX).reason == "No password is set."
    assert "plain HTTP" in provider.available(PLAIN).reason
    provider.set_password(GOOD, totp="off")
    assert provider.available(CTX).ok
    assert not provider.available(PUBLIC).ok
    assert "actl web login add totp" in provider.available(PUBLIC).reason
    assert not provider.available(PLAIN).ok
    _with_totp(provider, clock)
    assert provider.available(PUBLIC).ok


def test_plain_http_and_a_public_server_without_a_code_refuse_the_right_password(provider) -> None:
    provider.set_password(GOOD, totp="off")
    for ctx in (PLAIN, PUBLIC):
        with pytest.raises(Denied):
            _login(provider, ctx, password=GOOD)


# -- authenticator and recovery codes ------------------------------------------------------------


def test_the_code_is_needed_once_it_is_on(provider, clock) -> None:
    secret, _ = _with_totp(provider, clock)
    for body in ({}, {"otp": "000000"}, {"otp": int(_code(secret, clock))}):
        with pytest.raises(Denied):
            _login(provider, password=GOOD, **body)
        clock.advance(4000)
    found = _login(provider, password=GOOD, otp=_code(secret, clock))
    assert (found.provider, found.subject, found.amr) == ("password", "owner", ("pwd", "otp"))


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_a_code_works_once(provider, clock, offset: int) -> None:
    secret, _ = _with_totp(provider, clock)
    code = _code(secret, clock, offset)
    assert _login(provider, password=GOOD, otp=code)
    with pytest.raises(Denied):
        _login(provider, password=GOOD, otp=code)
    # a restart forgets the delays, not the used step
    again = PasswordProvider(Paths.from_env(), clock)
    with pytest.raises(Denied):
        _login(again, password=GOOD, otp=code)


def test_an_older_step_than_the_last_used_is_refused(provider, clock) -> None:
    secret, _ = _with_totp(provider, clock)
    assert _login(provider, password=GOOD, otp=_code(secret, clock, 1))
    with pytest.raises(Denied):
        _login(provider, password=GOOD, otp=_code(secret, clock))


def test_a_wrong_password_uses_no_code_up(provider, clock) -> None:
    secret, codes = _with_totp(provider, clock)
    code = _code(secret, clock)
    for body in ({"otp": code}, {"recovery": codes[0]}):
        with pytest.raises(Denied):
            _login(provider, password=OTHER, **body)
    assert _login(provider, password=GOOD, otp=code)
    assert _login(provider, password=GOOD, recovery=codes[0])


def test_a_code_and_a_recovery_code_together_are_refused(provider, clock) -> None:
    secret, codes = _with_totp(provider, clock)
    with pytest.raises(Denied):
        _login(provider, password=GOOD, otp=_code(secret, clock), recovery=codes[0])
    assert provider.state()["recovery_left"] == 10


def test_recovery_codes_work_once_each_and_are_stored_hashed(provider, clock) -> None:
    _, codes = _with_totp(provider, clock)
    text = (Paths.from_env().auth_dir / "password.json").read_text()
    assert not any(c in text or c.replace("-", "") in text for c in codes)
    assert _login(provider, password=GOOD, recovery=codes[3].lower().replace("-", " "))
    with pytest.raises(Denied):
        _login(provider, password=GOOD, recovery=codes[3])
    for code in codes[:3] + codes[4:]:
        assert _login(provider, password=GOOD, recovery=code).amr == ("pwd", "otp")
    assert provider.state()["recovery_left"] == 0
    used = [e for e in Audit(Paths.from_env()).tail() if e["action"] == "login.recovery_used"]
    assert len(used) == 10 and used[0]["address"] == "192.0.2.7"
    assert codes[0] not in json.dumps(used)


def test_new_recovery_codes_replace_the_old(provider, clock) -> None:
    _, old = _with_totp(provider, clock)
    new = provider.new_recovery_codes()
    with pytest.raises(Denied):
        _login(provider, password=GOOD, recovery=old[0])
    assert _login(provider, password=GOOD, recovery=new[0])


def test_recovery_codes_and_add_totp_need_their_base(provider, clock) -> None:
    secret = totp.new_secret()
    with pytest.raises(Refused, match="set a password first"):
        provider.add_totp(secret, _code(secret, clock))
    assert not provider.state()["totp"]
    provider.set_password(GOOD, totp="off")
    with pytest.raises(Refused, match="not on"):
        provider.new_recovery_codes()
    with pytest.raises(Refused, match="not right"):
        provider.add_totp(secret, "000000")
    assert len(provider.add_totp(secret, _code(secret, clock))) == 10
    assert provider.state()["totp"]
    provider.remove_totp()
    assert provider.state() == {**provider.state(), "totp": False, "recovery_left": 0, "set": True}


def test_a_new_password_can_keep_or_drop_the_second_factor(provider, clock) -> None:
    secret, codes = _with_totp(provider, clock)
    assert provider.set_password(OTHER, totp="keep") == {"recovery": [], "totp": True}
    assert _login(provider, password=OTHER, recovery=codes[0])
    with pytest.raises(Refused, match="not right"):
        provider.set_password(GOOD, totp=totp.new_secret(), otp=_code(secret, clock))
    assert _login(provider, password=OTHER, recovery=codes[1]), "a refusal changes nothing"
    assert provider.set_password(GOOD, totp="off") == {"recovery": [], "totp": False}
    assert provider.state()["recovery_left"] == 0


def test_forget_removes_everything(provider, clock) -> None:
    _with_totp(provider, clock)
    provider.forget(SUBJECT)
    assert provider.state() == {"set": False, "set_at": None, "totp": False, "recovery_left": 0}
    assert _stored()["hash"] is None and _stored()["totp"] is None


# -- enrolment from the browser ------------------------------------------------------------------


def _begin(provider, ctx=CTX, word=GOOD, mode="new") -> dict:
    return provider.begin(ctx, {"purpose": "enrol", "password": word, "totp": mode})


def test_enrolment_with_a_new_secret(provider, clock) -> None:
    found = _begin(provider)
    assert found["otpauth"].startswith("otpauth://totp/agentctl-core:owner@agents.example.com?")
    assert not provider.state()["set"], "nothing is written before the code is confirmed"
    done = provider.enrol(CTX, {"otp": _code(found["secret"], clock)})
    assert (done.provider, done.subject, done.label) == ("password", "owner", "Password")
    assert provider.state()["totp"] and provider.state()["recovery_left"] == 10
    # the confirming code is used up
    with pytest.raises(Denied):
        _login(provider, password=GOOD, otp=_code(found["secret"], clock))
    with pytest.raises(Denied):
        provider.enrol(CTX, {"otp": _code(found["secret"], clock, 1)})


def test_five_wrong_codes_drop_the_enrolment(provider, clock) -> None:
    secret = _begin(provider)["secret"]
    for _ in range(5):
        with pytest.raises(Denied) as refused:
            provider.enrol(CTX, {"otp": "abcdef"})
        assert refused.value.code == "otp"
    with pytest.raises(Denied) as gone:
        provider.enrol(CTX, {"otp": _code(secret, clock)})
    assert gone.value.code == "challenge" and not provider.state()["set"]


def test_an_enrolment_expires_is_replaced_and_is_bound_to_its_origin(provider, clock) -> None:
    _begin(provider, mode="off")
    clock.advance(600)
    with pytest.raises(Denied):
        provider.enrol(CTX, {})
    _begin(provider, mode="off")
    elsewhere = replace(CTX, public_origin="http://localhost:8790", rp_id="localhost")
    with pytest.raises(Denied):
        provider.enrol(elsewhere, {})
    _begin(provider, word=OTHER, mode="off")
    provider.enrol(CTX, {})
    assert provider.state()["recovery_left"] == 0
    assert _login(provider, password=OTHER)


def test_keep_makes_a_secret_only_when_there_is_none(provider, clock) -> None:
    secret = _begin(provider, mode="keep")["secret"]
    provider.enrol(CTX, {"otp": _code(secret, clock)})
    assert _begin(provider, word=OTHER, mode="keep") == {}
    provider.enrol(CTX, {})
    clock.advance(90)
    assert _login(provider, password=OTHER, otp=_code(secret, clock))


def test_keep_never_drops_a_needed_code(provider, clock) -> None:
    _with_totp(provider, clock)
    assert _begin(provider, PUBLIC, mode="keep") == {}
    provider.remove_totp()  # removed between the two steps
    with pytest.raises(Refused):
        provider.enrol(PUBLIC, {})


def test_enrolment_refusals(provider) -> None:
    with pytest.raises(Refused, match="authenticator"):
        _begin(provider, PUBLIC, mode="off")
    with pytest.raises(Refused, match="keep"):
        _begin(provider, mode="maybe")
    with pytest.raises(Refused, match="at least 12"):
        _begin(provider, word="short")
    with pytest.raises(Denied):
        _begin(provider, PLAIN)
    with pytest.raises(Denied):
        provider.begin(CTX, {"purpose": "enrol"})
    assert provider.begin(CTX, {"purpose": "login"}) == {}


# -- delays --------------------------------------------------------------------------------------


def _fail(provider, ctx=CTX) -> None:
    with pytest.raises(Denied):
        _login(provider, ctx, password=OTHER)


def _wait(provider, ctx=CTX) -> int:
    with pytest.raises(RateLimited) as limited:
        _login(provider, ctx, password=GOOD)
    return limited.value.retry_after


def test_delays_grow_after_four_failures(provider, derived, clock) -> None:
    provider.set_password(GOOD, totp="off")
    for _ in range(4):
        _fail(provider)
    _fail(provider)  # the fifth is still tried
    for expected in (30, 60, 120, 240, 480, 960, 1920, 3600, 3600):
        derived.clear()
        assert _wait(provider) == expected
        assert derived == [], "nothing is hashed while waiting"
        clock.advance(expected - 0.5)
        assert _wait(provider) == 1
        clock.advance(0.5)
        _fail(provider)


def test_success_clears_the_count(provider, clock) -> None:
    provider.set_password(GOOD, totp="off")
    for _ in range(4):
        _fail(provider)
    assert _login(provider, password=GOOD)
    for _ in range(5):
        _fail(provider)
    assert _wait(provider) == 30


def test_failures_are_forgotten_after_a_day(provider, clock) -> None:
    provider.set_password(GOOD, totp="off")
    for _ in range(4):
        _fail(provider)
    clock.advance(86401)
    for _ in range(4):
        _fail(provider)
    assert _login(provider, password=GOOD)


def test_an_ipv6_network_shares_one_count(provider) -> None:
    provider.set_password(GOOD, totp="off")
    for n in range(5):
        _fail(provider, replace(CTX, client=f"2001:db8:1:2::{n + 1}"))
    assert _wait(provider, replace(CTX, client="2001:db8:1:2:ffff::9")) == 30
    assert _login(provider, replace(CTX, client="2001:db8:1:3::1"), password=GOOD)
    assert _login(provider, password=GOOD)


def test_many_failures_from_many_places_slow_everybody(provider, clock) -> None:
    provider.set_password(GOOD, totp="off")
    for n in range(101):
        _fail(provider, replace(CTX, client=f"2001:db8:{n:x}::1"))
    assert _wait(provider, replace(CTX, client="198.51.100.9")) == 60
    clock.advance(60)
    assert _login(provider, password=GOOD)


def test_the_delay_table_is_bounded(provider, monkeypatch) -> None:
    monkeypatch.setattr(module, "CLIENTS_MAX", 3)
    delays = provider._delays
    for n in range(10):
        for _ in range(6):
            delays.fail(f"client{n}")
    assert len(delays._failed) == 3 and len(delays._until) <= 3
    assert len(delays._all) <= 1000


def test_tries_running_at_once_count_as_failures(provider) -> None:
    delays = provider._delays
    for _ in range(5):
        delays.enter("k")
    with pytest.raises(RateLimited):
        delays.enter("k")
    for _ in range(5):
        delays.fail("k")
        delays.leave("k")
    assert not delays._running


def test_after_a_wait_one_try_at_a_time(provider, clock) -> None:
    delays = provider._delays
    for _ in range(5):
        delays.fail("k")
    clock.advance(30)
    delays.enter("k")
    with pytest.raises(RateLimited):
        delays.enter("k")


# -- two hashes at once --------------------------------------------------------------------------


def test_at_most_two_hashes_run_and_the_rest_wait_or_are_refused(provider, monkeypatch) -> None:
    provider.set_password(GOOD, totp="off")
    release, running = threading.Event(), threading.Semaphore(0)

    def slow(word: str, salt: bytes) -> bytes:
        running.release()
        release.wait(10)
        return b""

    monkeypatch.setattr(module, "_derive", slow)
    results: list[str] = []

    def attempt(n: int) -> None:
        try:
            _login(provider, replace(CTX, client=f"198.51.100.{n}"), password=GOOD)
        except (Denied, RateLimited) as error:
            results.append(type(error).__name__)

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(2)]
    for thread in threads:
        thread.start()
    assert running.acquire(timeout=5) and running.acquire(timeout=5)
    monkeypatch.setattr(module, "SLOT_WAIT", 0.05)
    with pytest.raises(RateLimited):
        _login(provider, replace(CTX, client="198.51.100.9"), password=GOOD)
    monkeypatch.setattr(module, "SLOT_WAIT", 5.0)
    third = threading.Thread(target=attempt, args=(3,))
    third.start()
    assert not running.acquire(timeout=0.2), "the third waits for a slot"
    release.set()
    for thread in [*threads, third]:
        thread.join(10)
    assert results == ["Denied"] * 3


def test_a_password_changed_while_hashing_is_not_accepted(provider, monkeypatch) -> None:
    provider.set_password(GOOD, totp="off")
    cheap = module._derive

    def change_meanwhile(word: str, salt: bytes) -> bytes:
        found = cheap(word, salt)
        provider.forget(SUBJECT)
        return found

    monkeypatch.setattr(module, "_derive", change_meanwhile)
    with pytest.raises(Denied):
        _login(provider, password=GOOD)


def test_only_its_own_files_are_opened(provider, clock, monkeypatch) -> None:
    opened = set()
    real = module.JsonStore._load

    def load(store):
        opened.add(store.path.name)
        return real(store)

    monkeypatch.setattr(module.JsonStore, "_load", load)
    _, codes = _with_totp(provider, clock)
    _login(provider, password=GOOD, recovery=codes[0])
    assert opened <= {"password.json", "audit.jsonl"}


def test_the_codes_of_an_enrolment_are_handed_over_once(provider, clock) -> None:
    found = _begin(provider)
    provider.enrol(CTX, {"otp": _code(found["secret"], clock)})
    codes = provider.take_recovery_codes()
    assert len(codes) == 10 and provider.take_recovery_codes() == []
    clock.advance(90)
    assert _login(provider, password=GOOD, recovery=codes[0]).amr == ("pwd", "otp")
    # a changed password that keeps the authenticator makes no new codes
    _begin(provider, word=GOOD + "x", mode="keep")
    provider.enrol(CTX, {"otp": "123456"})
    assert provider.take_recovery_codes() == [] and provider.state()["recovery_left"] == 9
