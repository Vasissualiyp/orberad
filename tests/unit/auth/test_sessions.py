from __future__ import annotations

import json
import re
import stat
import threading

import pytest

from agentctl_core.auth import sessions
from agentctl_core.auth.sessions import (
    SessionStore,
    clear_cookie,
    cookie_name,
    marker_name,
    set_cookie,
)
from agentctl_core.auth.types import Identity
from agentctl_core.kernel.clock import FakeClock, parse
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths

DAY = 86400
WHO = Identity("pair", "pair:abc", amr=("pair",))


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


@pytest.fixture
def store(paths: Paths, clock: FakeClock) -> SessionStore:
    return SessionStore(paths, clock=clock, journal=Journal(paths.journal_dir, clock=clock))


def issue(store: SessionStore, name: str = "laptop", role: str = "owner"):
    return store.issue(WHO, name=name, role=role, method="pair", address="192.0.2.1", ua="x" * 999)


def on_disk(paths: Paths) -> dict:
    return json.loads((paths.auth_dir / "devices.json").read_text())


def journal_text(paths: Paths) -> str:
    return "".join(p.read_text() for p in paths.journal_dir.glob("*.jsonl"))


def other(paths: Paths, clock: FakeClock) -> SessionStore:
    """The same files seen by another process."""
    return SessionStore(paths, clock=clock)


def test_token_and_device_shape(store, paths) -> None:
    token, device = issue(store)
    assert len(token) == 43 and re.fullmatch(r"[A-Za-z0-9_-]+", token)
    assert re.fullmatch(r"[0-9a-f]{8}", device.id)
    assert (device.name, device.role, device.method, device.subject) == (
        "laptop",
        "owner",
        "pair",
        "pair:abc",
    )
    assert len(device.ua) == 200
    assert issue(store)[0] != token


def test_only_the_hash_is_stored(store, paths) -> None:
    token, device = issue(store)
    path = paths.auth_dir / "devices.json"
    assert token not in path.read_text()
    assert token not in journal_text(paths)
    assert len(on_disk(paths)["devices"][device.id]["hash"]) == 64
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.auth_dir.stat().st_mode) == 0o700


def test_a_loose_directory_is_tightened(store, paths) -> None:
    paths.auth_dir.mkdir(parents=True, mode=0o755, exist_ok=True)
    paths.auth_dir.chmod(0o755)
    issue(store)
    assert stat.S_IMODE(paths.auth_dir.stat().st_mode) == 0o700


def test_the_state_directory_is_created_private(store, paths) -> None:
    issue(store)
    assert stat.S_IMODE(paths.state_dir.stat().st_mode) == 0o700


def test_name_and_role_are_checked(store) -> None:
    _, device = issue(store, name="a\x1b[2J\nb" + "c" * 80)
    assert device.name.startswith("a [2J b") and len(device.name) <= 40
    assert issue(store, name="  ")[1].name == "device"
    with pytest.raises(Refused):
        issue(store, role="admin")


def test_lookup(store) -> None:
    token, device = issue(store)
    assert store.lookup(token).id == device.id
    assert store.lookup(token + "x") is None
    assert store.lookup("") is None
    assert store.lookup("\udcff") is None


def test_long_token_is_not_hashed(store, monkeypatch) -> None:
    monkeypatch.setattr(sessions, "digest", lambda _: pytest.fail("hashed"))
    assert store.lookup("a" * 201) is None


@pytest.mark.parametrize(("after", "reason"), [(7 * DAY + 1, "idle"), (90 * DAY, "expired")])
def test_expiry_on_lookup(store, paths, clock, after, reason) -> None:
    token, device = issue(store)
    clock.advance(after)
    assert store.lookup(token) is None
    row = on_disk(paths)["devices"][device.id]
    assert row["revoked_reason"] == reason and "hash" not in row
    assert not store.valid(device.id)
    assert '"device.revoked"' in journal_text(paths)


def test_absolute_expiry_ends_a_busy_device(store, clock) -> None:
    token, _ = issue(store)
    for _day in range(89):
        clock.advance(DAY)
        assert store.lookup(token)
    clock.advance(DAY)
    assert store.lookup(token) is None
    assert store.revoked()[0].revoked_reason == "expired"


class Settings:
    def __init__(self, **values: object) -> None:
        self.values = {f"web.session.{k}": v for k, v in values.items()}

    def get(self, key: str, default: object = None) -> object:
        return self.values.get(key, default)


def test_configured_limits(paths, clock) -> None:
    store = SessionStore(paths, clock=clock, config=Settings(idle_days=0, absolute_days=30.0))
    token, _ = issue(store)
    clock.advance(29 * DAY)
    assert store.lookup(token)
    clock.advance(DAY)
    assert store.lookup(token) is None


@pytest.mark.parametrize("bad", [-1, "7", True, float("nan"), float("inf"), 1e12])
def test_bad_limits_fall_back(paths, clock, bad) -> None:
    store = SessionStore(paths, clock=clock, config=Settings(idle_days=bad, absolute_days=bad))
    token, _ = issue(store)
    clock.advance(6 * DAY)
    assert store.lookup(token)
    clock.advance(8 * DAY)
    assert store.lookup(token) is None


def test_last_seen_is_throttled(store, paths, clock) -> None:
    token, device = issue(store)
    rev = on_disk(paths)["rev"]
    clock.advance(300)
    store.lookup(token)
    assert on_disk(paths)["rev"] == rev
    clock.advance(400)
    seen = store.lookup(token, address="192.0.2.9")
    store.lookup(token)
    assert on_disk(paths)["rev"] == rev + 1
    assert seen.last_address == "192.0.2.9" and seen.last_seen != device.last_seen


def test_unknown_keys_survive(store, paths, clock) -> None:
    token, device = issue(store)
    path = paths.auth_dir / "devices.json"
    data = on_disk(paths)
    data["later"] = 1
    data["devices"][device.id]["later"] = [2]
    path.write_text(json.dumps(data))
    clock.advance(700)
    assert store.lookup(token)
    store.revoke(device.id)
    assert on_disk(paths)["later"] == 1
    assert on_disk(paths)["devices"][device.id]["later"] == [2]


def test_an_unreadable_row_is_refused(store, paths) -> None:
    token, device = issue(store)
    data = on_disk(paths)
    data["devices"][device.id]["expires_at"] = "soon"
    data["devices"]["junk"] = 5
    (paths.auth_dir / "devices.json").write_text(json.dumps(data))
    assert store.lookup(token) is None
    assert "hash" not in on_disk(paths)["devices"][device.id], "revoked even if unreadable"
    assert store.devices() == [] and [d.id for d in store.revoked()] == [device.id]


def test_concurrent_lookups_and_sweeps(store, paths, clock) -> None:
    tokens = [issue(store, str(i))[0] for i in range(10)]
    failures: list[BaseException] = []

    def run() -> None:
        try:
            for _ in range(20):
                assert all(store.lookup(t) for t in tokens)
                store.sweep()
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert failures == []


def test_revoke_from_another_process_takes_effect(store, paths, clock) -> None:
    token, device = issue(store)
    assert store.lookup(token) and store.valid(device.id)
    other(paths, clock).revoke(device.id)
    assert store.lookup(token) is None
    assert not store.valid(device.id)


def test_revoke(store, paths) -> None:
    token, device = issue(store)
    gone = store.revoke(device.id, reason="lost")
    assert gone.revoked_reason == "lost" and gone.revoked_at
    assert store.lookup(token) is None and store.devices() == []
    assert store.revoke(device.id).revoked_reason == "lost"
    assert journal_text(paths).count('"device.revoked"') == 1
    with pytest.raises(NotFound):
        store.revoke("00000000")


def test_revoke_all_keeps_one(store, clock) -> None:
    first = issue(store, "a")[1]
    clock.advance(1)
    second = issue(store, "b")[1]
    clock.advance(1)
    third = issue(store, "c")[1]
    assert [d.name for d in store.devices()] == ["c", "b", "a"]
    assert {d.id for d in store.revoke_all(keep=second.id)} == {first.id, third.id}
    assert [d.id for d in store.devices()] == [second.id]
    assert len(store.revoke_all()) == 1


def test_revoked_rows_are_dropped_after_30_days(store, paths, clock) -> None:
    device = issue(store)[1]
    store.revoke(device.id)
    clock.advance(30 * DAY - 10)
    assert [d.id for d in store.revoked()] == [device.id]
    store.sweep()
    assert device.id in on_disk(paths)["devices"]
    clock.advance(20)
    assert store.revoked() == []
    assert store.sweep() == []
    assert on_disk(paths)["devices"] == {}


def test_sweep(store, paths, clock) -> None:
    issue(store, "a")
    rev = on_disk(paths)["rev"]
    assert store.sweep() == []
    assert on_disk(paths)["rev"] == rev
    clock.advance(8 * DAY)
    assert [d.revoked_reason for d in store.sweep()] == ["idle"]


def test_sweep_keeps_recently_served_devices(store, paths, clock) -> None:
    token, device = issue(store)
    issue(store, "unused")
    clock.advance(7 * DAY - 60)
    assert store.lookup(token)
    data = on_disk(paths)  # as if the write of last_seen had never landed
    for row in data["devices"].values():
        row["last_seen"] = row["created"]
    (paths.auth_dir / "devices.json").write_text(json.dumps(data))
    clock.advance(19 * 60)
    assert [d.name for d in store.sweep()] == ["unused"]
    assert store.valid(device.id)
    clock.advance(2 * 60)
    assert not store.valid(device.id)
    assert [d.id for d in store.sweep()] == [device.id]


def test_cookie_headers() -> None:
    assert cookie_name("abc", True) == "__Host-actl_abc"
    assert cookie_name("abc", False) == "actl_abc"
    assert set_cookie("__Host-actl_abc", "t0k-_", secure=True, max_age=60) == (
        "__Host-actl_abc=t0k-_; HttpOnly; SameSite=Strict; Path=/; Max-Age=60; Secure"
    )
    assert set_cookie("actl_abc", "t", secure=False, max_age=60) == (
        "actl_abc=t; HttpOnly; SameSite=Strict; Path=/; Max-Age=60"
    )
    assert clear_cookie("actl_abc", secure=False) == (
        "actl_abc=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
    )
    for name, value in [("a", "x; Domain=example.com"), ("a\r\nX", "x")]:
        with pytest.raises(ValueError, match="cookie"):
            set_cookie(name, value, secure=True, max_age=1)


@pytest.mark.parametrize(
    ("lifetime", "seconds"),
    [(None, 90 * DAY), (DAY, DAY), (1000 * DAY, 90 * DAY), (0, 0), (-5, 0)],
)
def test_a_lifetime_only_shortens(store, clock, lifetime, seconds) -> None:
    token, device = store.issue(WHO, name="x", role="owner", method="pair", lifetime=lifetime)
    assert parse(device.expires_at) == pytest.approx(clock.now() + seconds)
    assert bool(store.lookup(token)) is (seconds > 0)


def test_a_short_session_ends_after_a_day(store, clock) -> None:
    token, _ = store.issue(WHO, name="x", role="owner", method="pair", lifetime=DAY)
    clock.advance(DAY - 1)
    assert store.lookup(token)
    clock.advance(1)
    assert store.lookup(token) is None
    assert store.revoked()[0].revoked_reason == "expired"


def test_revoke_where(store, paths) -> None:
    def make(method: str, subject: str) -> str:
        who = Identity(method, subject, device_hint="node1")
        return store.issue(who, name=subject, role="owner", method=method)[1].id

    first, second = make("passkey", "a"), make("passkey", "a")
    other, password = make("passkey", "b"), make("password", "owner")
    gone = store.revoke_where(method="passkey", subject="a", keep=first)
    assert [d.id for d in gone] == [second]
    assert gone[0].revoked_reason == "method_removed"
    assert {d.id for d in store.devices()} == {first, other, password}
    assert "method_removed" in journal_text(paths)
    gone = store.revoke_where(method="passkey", reason="setup")
    assert {(d.id, d.revoked_reason) for d in gone} == {(first, "setup"), (other, "setup")}
    assert [d.id for d in store.devices()] == [password]
    assert store.revoke_where(method="passkey") == []
    assert store.revoke_where(method="password", subject="someone else") == []


def test_the_signed_out_marker_name() -> None:
    assert marker_name("abc", True) == "__Host-actl_out_abc"
    assert marker_name("abc", False) == "actl_out_abc"
