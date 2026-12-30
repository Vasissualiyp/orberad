"""The Web Push key, the subscriptions and each device's settings, under `<state>/push/`."""

from __future__ import annotations

import base64
import contextlib
import logging
from typing import Any
from urllib.parse import urlsplit

from agentctl_core.kernel import log
from agentctl_core.kernel.clock import Clock, SystemClock, iso
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore, ensure_dir
from agentctl_core.notify import policy, webpush

MAX_DEVICES = 50
GONE = frozenset({404, 410})  # the subscription does not exist any more
AUTH = frozenset({400, 401, 403})  # refused: wrong key or malformed
LIMITS = {"gone": 1, "auth": 3, "soft": 8}  # failures that drop a subscription
SERVICES = (
    (".googleapis.com", "fcm"),
    (".mozilla.com", "mozilla"),
    (".push.apple.com", "apple"),
)


def _log() -> logging.Logger:
    return log.get("push")


def service_of(endpoint: str) -> str:
    host = (urlsplit(endpoint).hostname or "").lower()
    return next((name for suffix, name in SERVICES if host.endswith(suffix)), "other")


def _zero() -> dict[str, int]:
    return dict.fromkeys(LIMITS, 0)


class PushStore:
    def __init__(self, paths: Paths, *, clock: Clock | None = None) -> None:
        self._clock = clock or SystemClock()
        self._dir = paths.state_dir / "push"
        self._vapid = self._file("vapid.json")
        self._subs = self._file("subscriptions.json", lambda: {"devices": {}})
        self._settings = self._file("settings.json", lambda: {"devices": {}})

    def now(self) -> float:
        return self._clock.now()

    def _file(self, name: str, default: Any = None) -> JsonStore:
        return JsonStore(self._dir / name, default=default, clock=self._clock)

    def _private_dir(self) -> None:
        ensure_dir(self._dir)
        if self._dir.stat().st_mode & 0o077:
            self._dir.chmod(0o700)

    # -- the server's key

    def vapid(self) -> tuple[bytes, str]:
        """(private key as DER, public key as base64url), generated on first use. A new key
        empties the subscriptions: they were made for the old one and cannot be served."""
        self._private_dir()
        found = _key_of(self._vapid.read())
        if found:
            return found
        with self._vapid.lock():
            found = _key_of(self._vapid.read())
            if found:
                return found
            private, public = webpush.generate_key()
            # Emptied first: a crash in between must not keep subscriptions with a new key.
            self._subs.update(lambda data: {**data, "devices": {}} if data["devices"] else None)
            row = {
                "private": base64.urlsafe_b64encode(private).decode(),
                "public": public,
                "created": iso(clock=self._clock),
            }
            self._vapid.write(row)
            return private, public

    # -- subscriptions

    def subscription(self, device: str) -> dict[str, Any] | None:
        return self._subs.read()["devices"].get(device)

    def devices(self) -> list[str]:
        return list(self._subs.read()["devices"])

    def subscribe(self, device: str, sub: dict[str, Any], ua: str) -> None:
        """Replace this device's subscription. The endpoint and keys are checked by the caller."""
        keys = sub.get("keys") if isinstance(sub.get("keys"), dict) else sub
        row = {"endpoint": sub.get("endpoint"), "p256dh": keys.get("p256dh")}
        row["auth"] = keys.get("auth")
        if not all(isinstance(v, str) and v for v in row.values()):
            raise Refused("bad_request", "a subscription needs an endpoint and two keys")
        row.update(
            created=iso(clock=self._clock),
            ok_at=None,
            fails=_zero(),
            service=service_of(row["endpoint"]),
            ua=str(ua)[:120],
        )

        def put(data: dict) -> dict:
            devices = data["devices"]
            # A browser profile paired again keeps its endpoint: it belongs to the new device.
            for other in [d for d, e in devices.items() if e["endpoint"] == row["endpoint"]]:
                del devices[other]
            if device not in devices and len(devices) >= MAX_DEVICES:
                raise Refused("bad_request", "too many subscriptions")
            devices[device] = row
            return data

        # A subscription is made for a key: it must not be the first use that generates one,
        # as a new key empties the subscriptions.
        if webpush.available():
            self.vapid()
        self._private_dir()
        self._subs.update(put)

    def unsubscribe(self, device: str) -> bool:
        return self._drop(self._subs, {device})

    def record(self, device: str, status: int | None, *, endpoint: str | None = None) -> bool:
        """Book the outcome of a send; True when the subscription was dropped. With `endpoint`,
        an outcome of a subscription that has been replaced since is ignored."""
        dropped = False

        def book(data: dict) -> dict | None:
            nonlocal dropped
            row = data["devices"].get(device)
            if row is None or (endpoint and row["endpoint"] != endpoint):
                return None
            if status is not None and 200 <= status < 300:
                row.update(fails=_zero(), ok_at=iso(clock=self._clock))
                return data
            kind = "gone" if status in GONE else "auth" if status in AUTH else "soft"
            row["fails"][kind] += 1
            if row["fails"][kind] >= LIMITS[kind]:
                del data["devices"][device]
                dropped = True
                _log().info("subscription of %s dropped after status %s", device, status)
            return data

        self._subs.update(book)
        return dropped

    # -- settings

    def settings(self, device: str) -> dict[str, Any]:
        return policy.normalise(self._settings.read()["devices"].get(device))

    def save_settings(self, device: str, patch: dict[str, Any]) -> dict[str, Any]:
        """`patch` over the stored settings; `kinds` and `channels` merge switch by switch."""
        saved: dict[str, Any] = {}

        def put(data: dict) -> dict:
            merged = policy.normalise(data["devices"].get(device))
            for key, value in patch.items():
                if key in ("kinds", "channels") and isinstance(value, dict):
                    merged[key] = {**merged[key], **value}
                else:
                    merged[key] = value
            saved.update(policy.normalise(merged))
            data["devices"][device] = saved
            return data

        self._private_dir()
        self._settings.update(put)
        return saved

    # -- devices that are gone

    def forget(self, device: str) -> None:
        for store in (self._subs, self._settings):
            try:
                self._drop(store, {device})
            except Exception:  # revoking a device must not fail because of its notifications
                with contextlib.suppress(Exception):
                    _log().exception("cannot forget device %s", device)

    def prune(self, live: set[str]) -> list[str]:
        """Forget every device not in `live`; returns them."""
        known = set(self._subs.read()["devices"]) | set(self._settings.read()["devices"])
        gone = sorted(known - live)
        if gone:
            self._drop(self._subs, set(gone))
            self._drop(self._settings, set(gone))
        return gone

    def _drop(self, store: JsonStore, devices: set[str]) -> bool:
        if not devices & set(store.read()["devices"]):
            return False
        dropped = False

        def take(data: dict) -> dict | None:
            nonlocal dropped
            for device in devices:
                dropped = data["devices"].pop(device, None) is not None or dropped
            return data if dropped else None

        store.update(take)
        return dropped


def _key_of(data: dict) -> tuple[bytes, str] | None:
    """The stored key pair; None when there is none or it cannot be read as one."""
    try:
        private = base64.urlsafe_b64decode(data["private"])
        public = data["public"]
        return (private, public) if webpush.public_of(private) == public else None
    except (KeyError, TypeError, ValueError):
        return None
