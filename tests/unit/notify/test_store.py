"""The key, the subscriptions and the settings on disk."""

from __future__ import annotations

import base64
import json
import stat
from pathlib import Path

import pytest

from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.notify import policy
from agentctl_core.notify.store import PushStore, service_of


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return Paths.from_env({"ACTL_HOME": str(tmp_path)})


@pytest.fixture
def store(paths: Paths) -> PushStore:
    return PushStore(paths, clock=FakeClock())


def sub(name: str = "a") -> dict:
    return {"endpoint": f"https://push.example.com/{name}", "keys": {"p256dh": "P", "auth": "A"}}


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_the_key_is_made_once_and_private(paths: Paths, store: PushStore) -> None:
    private, public = store.vapid()
    assert PushStore(paths).vapid() == (private, public)
    assert len(base64.urlsafe_b64decode(public + "=")) == 65
    assert mode(paths.state_dir / "push") == 0o700
    assert mode(paths.state_dir / "push" / "vapid.json") == 0o600
    store.subscribe("d1", sub(), "ua")
    assert mode(paths.state_dir / "push" / "subscriptions.json") == 0o600
    store.save_settings("d1", {})
    assert mode(paths.state_dir / "push" / "settings.json") == 0o600
    secret = json.loads((paths.state_dir / "push" / "vapid.json").read_text())["private"]
    assert secret not in json.dumps([store.subscription("d1"), store.settings("d1")])


def test_an_open_directory_is_closed(paths: Paths, store: PushStore) -> None:
    (paths.state_dir / "push").mkdir(parents=True, mode=0o755)
    store.subscribe("d1", sub(), "ua")
    assert mode(paths.state_dir / "push") == 0o700


@pytest.mark.parametrize("content", ["{broken", '{"v":1,"private":"AAAA","public":"B"}'])
def test_a_new_key_empties_the_subscriptions(paths: Paths, store: PushStore, content) -> None:
    first = store.vapid()
    store.subscribe("d1", sub(), "ua")
    assert store.vapid() == first and store.devices() == ["d1"]
    (paths.state_dir / "push" / "vapid.json").write_text(content)
    assert store.vapid() != first and store.devices() == []


def test_a_subscription(store: PushStore) -> None:
    store.subscribe("d1", sub(), "u" * 200)
    row = store.subscription("d1")
    assert (row["endpoint"], row["p256dh"], row["auth"]) == (sub()["endpoint"], "P", "A")
    assert row["fails"] == {"gone": 0, "auth": 0, "soft": 0} and len(row["ua"]) == 120
    store.subscribe("d1", sub("b"), "")
    assert store.devices() == ["d1"] and store.subscription("d1")["endpoint"].endswith("/b")
    assert store.unsubscribe("d1") is True and store.unsubscribe("d1") is False
    assert store.subscription("d1") is None
    with pytest.raises(Refused):
        store.subscribe("d1", {"endpoint": "https://push.example.com/x"}, "")


def test_the_key_exists_before_the_first_subscription(paths: Paths, store: PushStore) -> None:
    store.subscribe("d1", sub(), "")
    assert (paths.state_dir / "push" / "vapid.json").is_file()
    store.vapid()
    assert store.devices() == ["d1"]


def test_an_endpoint_belongs_to_one_device(store: PushStore) -> None:
    store.subscribe("d1", sub(), "")
    store.subscribe("d2", sub(), "")
    assert store.devices() == ["d2"]


def test_at_most_fifty(store: PushStore) -> None:
    for number in range(50):
        store.subscribe(f"d{number}", sub(str(number)), "")
    with pytest.raises(Refused, match="too many subscriptions"):
        store.subscribe("d50", sub("50"), "")
    store.subscribe("d0", sub("other"), "")  # replacing its own is fine
    store.subscribe("d50", sub("1"), "")  # so is taking over an endpoint
    assert len(store.devices()) == 50


@pytest.mark.parametrize(
    ("status", "tries"),
    [(404, 1), (410, 1), (400, 3), (401, 3), (403, 3), (429, 8), (500, 8), (None, 8), (301, 8)],
)
def test_failures_drop_in_the_end(store: PushStore, status, tries: int) -> None:
    store.subscribe("d1", sub(), "")
    assert [store.record("d1", status) for _ in range(tries)] == [False] * (tries - 1) + [True]
    assert store.subscription("d1") is None
    assert store.record("d1", status) is False


def test_success_resets_the_counts(store: PushStore) -> None:
    store.subscribe("d1", sub(), "")
    for _ in range(2):
        store.record("d1", 403)
        store.record("d1", None)
    assert store.record("d1", 201) is False
    row = store.subscription("d1")
    assert row["ok_at"] and row["fails"] == {"gone": 0, "auth": 0, "soft": 0}


def test_the_outcome_of_a_replaced_subscription_is_ignored(store: PushStore) -> None:
    store.subscribe("d1", sub("new"), "")
    assert store.record("d1", 410, endpoint=sub("old")["endpoint"]) is False
    assert store.devices() == ["d1"]


def test_settings_merge(store: PushStore) -> None:
    assert store.settings("d1") == policy.DEFAULTS
    store.save_settings("d1", {"kinds": {"done": False}, "show_text": True})
    saved = store.save_settings("d1", {"kinds": {"limited": True}, "channels": {"page": False}})
    assert saved == store.settings("d1")
    assert saved["kinds"] == {"done": False, "limited": True} and saved["show_text"] is True
    assert saved["channels"] == {"webpush": True, "page": False}
    quiet = {"from": "22:00", "to": "07:00", "tz": "+01:00"}
    assert store.save_settings("d1", {"quiet": quiet})["quiet"] == quiet
    assert store.save_settings("d1", {"quiet": None})["quiet"] is None


def test_forget(store: PushStore) -> None:
    store.subscribe("d1", sub(), "")
    store.save_settings("d1", {"show_text": True})
    store.forget("d1")
    store.forget("never")
    assert store.devices() == [] and store.settings("d1") == policy.DEFAULTS


def test_forget_never_raises(paths: Paths, store: PushStore) -> None:
    (paths.state_dir / "push" / "subscriptions.json").mkdir(parents=True)
    store.forget("d1")


def test_prune(store: PushStore) -> None:
    store.subscribe("d1", sub("1"), "")
    store.subscribe("d2", sub("2"), "")
    store.save_settings("d3", {"show_text": True})
    assert store.prune({"d1", "d4"}) == ["d2", "d3"]
    assert store.devices() == ["d1"] and store.settings("d3")["show_text"] is False
    assert store.prune({"d1"}) == []


@pytest.mark.parametrize(
    ("host", "service"),
    [
        ("fcm.googleapis.com", "fcm"),
        ("updates.push.services.mozilla.com", "mozilla"),
        ("web.push.apple.com", "apple"),
        ("push.example.com", "other"),
        ("evilgoogleapis.com", "other"),
    ],
)
def test_the_service_name(host: str, service: str) -> None:
    assert service_of(f"https://{host}/x") == service
