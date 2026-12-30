from __future__ import annotations

import stat

import pytest

from agentctl_core.auth.identities import Identities
from agentctl_core.auth.types import Identity
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.paths import Paths


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


def test_add_remove_match_block_persist(paths) -> None:
    store = Identities(paths, clock=FakeClock())
    who = Identity("sso", "s1", device_hint="d1")
    assert not store.match(who)
    store.add("sso", "s1", label="alice", by="cli")
    store.add("sso", "s1", label="alice again")
    again = Identities(paths)
    assert again.match(who)
    assert [(e["subject"], e["label"]) for e in again.list()["items"]] == [("s1", "alice again")]
    store.block("sso", "d1")
    store.block("sso", "d1")
    assert len(again.list()["blocked"]) == 1
    assert not again.match(who)
    assert again.match(Identity("sso", "s1"))
    store.unblock("sso", "d1")
    assert again.match(who)
    store.remove("sso", "s1")
    store.remove("sso", "s1")
    assert not again.match(who)
    assert stat.S_IMODE((paths.auth_dir / "identities.json").stat().st_mode) == 0o600


def test_match_is_exact(paths) -> None:
    store = Identities(paths)
    store.add("sso", "Alice")
    assert not store.match(Identity("sso", "alice"))
    assert not store.match(Identity("other", "Alice"))


def test_a_block_belongs_to_its_provider(paths) -> None:
    store = Identities(paths)
    store.add("a", "s")
    store.block("b", "d1")
    assert store.match(Identity("a", "s", device_hint="d1"))


def test_empty_values_are_refused(paths) -> None:
    store = Identities(paths)
    for call in (store.add, store.block):
        with pytest.raises(ValueError, match="empty"):
            call("sso", "")
