"""Which provider identities are the owner, which machines an ambient method may sign in from, and
which devices may not return by themselves."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import private_dir
from agentctl_core.auth.types import Identity
from agentctl_core.kernel.clock import Clock, SystemClock, iso
from agentctl_core.kernel.store import JsonStore

if TYPE_CHECKING:
    from agentctl_core.kernel.paths import Paths

Entries = list[dict[str, Any]]


def _without(entries: Entries, key: str, provider: str, value: str) -> Entries:
    return [e for e in entries if (e.get("provider"), e.get(key)) != (provider, value)]


def _require(provider: str, value: str) -> None:
    if not provider or not value:
        raise ValueError("provider and id must not be empty")


class Identities:
    """<state>/auth/identities.json"""

    def __init__(self, paths: Paths, *, clock: Clock | None = None) -> None:
        self._clock = clock or SystemClock()
        self._directory = paths.auth_dir
        self._store = JsonStore(
            paths.auth_dir / "identities.json",
            default=lambda: {"items": [], "blocked": []},
            clock=self._clock,
        )

    def _change(self, key: str, fn: Callable[[Entries], Entries]) -> None:
        private_dir(self._directory)

        def apply(data: dict[str, Any]) -> dict[str, Any] | None:
            old = data.get(key, [])
            new = fn(old)
            return None if new == old else {**data, key: new}

        self._store.update(apply)

    def match(self, identity: Identity) -> bool:
        """True only for a listed (provider, subject) on a device hint that is not blocked."""
        data = self._store.read()
        provider = identity.provider
        listed = any(
            (e.get("provider"), e.get("subject")) == (provider, identity.subject)
            for e in data.get("items", [])
        )
        blocked = any(
            (e.get("provider"), e.get("device_hint")) == (provider, identity.device_hint)
            for e in data.get("blocked", [])
        )
        return bool(identity.subject) and listed and not (identity.device_hint and blocked)

    def add(self, provider: str, subject: str, *, label: str = "", by: str = "") -> None:
        _require(provider, subject)
        entry = {
            "provider": provider,
            "subject": subject,
            "label": label,
            "by": by,
            "added": iso(self._clock.now()),
        }
        self._change("items", lambda es: [*_without(es, "subject", provider, subject), entry])

    def remove(self, provider: str, subject: str) -> None:
        self._change("items", lambda es: _without(es, "subject", provider, subject))
        self._change("machines", lambda es: _without(es, "subject", provider, subject))

    def block(self, provider: str, device_hint: str, *, label: str = "") -> None:
        """`label` is what the owner called the device."""
        _require(provider, device_hint)
        entry = {"provider": provider, "device_hint": device_hint, "at": iso(self._clock.now())}
        if label:
            entry["label"] = label
        self._change(
            "blocked",
            lambda es: [*_without(es, "device_hint", provider, device_hint), entry],
        )

    def unblock(self, provider: str, device_hint: str) -> None:
        self._change("blocked", lambda es: _without(es, "device_hint", provider, device_hint))

    def remember(self, identity: Identity, *, by: str) -> None:
        """The owner confirmed the machine of `identity` with the method `by`."""
        provider, hint = identity.provider, identity.device_hint or ""
        _require(provider, hint)
        entry = {
            "provider": provider,
            "device_hint": hint,
            "subject": identity.subject,
            "label": identity.label,
            "by": by,
            "at": iso(self._clock.now()),
        }
        self._change("machines", lambda es: [*_without(es, "device_hint", provider, hint), entry])

    def knows(self, identity: Identity) -> bool:
        """Whether the owner confirmed this machine for this very user of it."""
        wanted = (identity.provider, identity.device_hint, identity.subject)
        return bool(identity.device_hint) and any(
            (e.get("provider"), e.get("device_hint"), e.get("subject")) == wanted
            for e in self._store.read().get("machines", [])
        )

    def forget_machine(self, provider: str, device_hint: str) -> bool:
        """False when it was not known."""
        known = self.list()["machines"]
        self._change("machines", lambda es: _without(es, "device_hint", provider, device_hint))
        return any((e["provider"], e["device_hint"]) == (provider, device_hint) for e in known)

    def offer(self, provider: str, seconds: float) -> float:
        """Show the button of this provider although nobody is listed; returns until when. It
        lets nobody in."""
        now = self._clock.now()
        entry = {"provider": provider, "at": now, "until": now + seconds}
        self._change("offered", lambda es: [entry, *(e for e in es if now < e["until"])])
        return now + seconds

    def offered(self, provider: str) -> bool:
        now = self._clock.now()  # a clock set back must not keep an offer open
        return any(
            e.get("provider") == provider and e["at"] <= now < e["until"]
            for e in self._store.read().get("offered", [])
        )

    def list(self) -> dict[str, Any]:
        data = self._store.read()
        return {key: data.get(key, []) for key in ("items", "blocked", "machines")}
