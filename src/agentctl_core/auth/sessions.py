"""Device sessions: one revocable token per paired device; only its hash is stored."""

from __future__ import annotations

import re
import secrets
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import CHANNEL, ROLES, clean_name, digest, private_dir
from agentctl_core.auth.types import Device, Identity
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import Clock, SystemClock, iso, parse
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import Event

if TYPE_CHECKING:
    from agentctl_core.kernel.config import Config
    from agentctl_core.kernel.journal import Journal
    from agentctl_core.kernel.paths import Paths

TOKEN_MAX = 200
TOUCH_EVERY = 600.0  # last_seen is written at most this often per device
SERVED_KEEP = 2 * TOUCH_EVERY  # a sweep never expires a device served this recently
REVOKED_KEEP = 30 * 86400.0
DAY = 86400.0
LONGEST_DAYS = 36500  # longer lifetimes would leave the calendar
COOKIE_NAME = re.compile(r"[A-Za-z0-9_.-]+\Z")
COOKIE_VALUE = re.compile(r"[A-Za-z0-9_-]*\Z")

Rows = dict[str, dict[str, Any]]


def _active(row: object) -> bool:
    return isinstance(row, dict) and not row.get("revoked_at")


def _stale(row: object, now: float) -> bool:
    """A revoked row that has been listed long enough."""
    if not isinstance(row, dict) or _active(row):
        return False
    return parse(row["revoked_at"]) < now - REVOKED_KEEP


def _device(row: dict[str, Any]) -> Device | None:
    """The row without its hash; None for a row this program cannot read."""
    try:
        return from_dict(Device, row)
    except ValueError:
        return None


def _prune(rows: Rows, now: float) -> bool:
    old = [i for i, r in rows.items() if _stale(r, now)]
    for device_id in old:
        del rows[device_id]
    return bool(old)


def _tombstone(row: dict[str, Any], reason: str, now: float) -> None:
    row.pop("hash", None)
    row["revoked_at"] = iso(now)
    row["revoked_reason"] = reason


class SessionStore:
    """<state>/auth/devices.json, shared by every process of this program."""

    def __init__(
        self,
        paths: Paths,
        *,
        config: Config | None = None,
        clock: Clock | None = None,
        journal: Journal | None = None,
    ) -> None:
        self._clock = clock or SystemClock()
        self._journal = journal
        self._idle = self._days(config, "web.session.idle_days", 7.0)
        self._absolute = self._days(config, "web.session.absolute_days", 90.0) or 90 * DAY
        self._path: Path = paths.auth_dir / "devices.json"
        self._store = JsonStore(self._path, default=lambda: {"devices": {}}, clock=self._clock)
        self._lock = threading.Lock()
        self._signature: tuple[int, ...] | None = None
        self._by_hash: dict[str, str] = {}
        self._rows: Rows = {}
        self._served: dict[str, float] = {}  # device id -> monotonic time of the last lookup

    @staticmethod
    def _days(config: Config | None, key: str, default: float) -> float:
        value = config.get(key, default) if config is not None else default
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not 0 <= value <= LONGEST_DAYS
        ):
            value = default
        return value * DAY

    # -- reading ---------------------------------------------------------------------------------

    def _load(self) -> tuple[Rows, dict[str, str]]:
        """The rows on disk, reread only when the file was replaced (another process revoked)."""
        try:
            st = self._path.stat()
            signature = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        except FileNotFoundError:
            signature = None
        with self._lock:
            if signature is None or signature != self._signature:
                self._remember(self._store.read())
                self._signature = signature
            return self._rows, self._by_hash

    def _remember(self, data: dict[str, Any]) -> None:
        self._rows = {i: r for i, r in data.get("devices", {}).items() if isinstance(r, dict)}
        self._by_hash = {r["hash"]: i for i, r in self._rows.items() if r.get("hash")}

    def _recently_served(self, device_id: str) -> bool:
        seen = self._served.get(device_id)
        return seen is not None and self._clock.monotonic() - seen < SERVED_KEEP

    def _overdue(self, row: dict[str, Any], now: float) -> str | None:
        """Why an active row must be expired now: "expired", "idle" or None."""
        if now >= parse(row.get("expires_at")):
            return "expired"
        if self._idle and now - parse(row.get("last_seen") or row.get("created")) > self._idle:
            return "idle"
        return None

    # -- writing ---------------------------------------------------------------------------------

    def _change(self, fn: Callable[[Rows], bool]) -> None:
        """Run `fn` on the rows under the file lock and write them when it returns True."""
        private_dir(self._path.parent)

        def apply(data: dict[str, Any]) -> dict[str, Any] | None:
            rows = data.setdefault("devices", {})
            return data if fn(rows) else None

        self._store.update(apply)
        with self._lock:
            self._signature = None

    def _emit(self, name: str, data: dict[str, Any]) -> None:
        if self._journal is None:
            return
        try:
            self._journal.append(Event(name=name, data=data, origin="core"))
        except (OSError, ValueError) as error:
            # The store already changed; a full disk must not undo or hide that.
            log.get("auth").warning("cannot journal %s: %s", name, error)

    def _revoke(self, pick: Callable[[Rows], list[tuple[str, str]]]) -> list[Device]:
        """Revoke the (device id, reason) pairs `pick` chooses from the rows as they are now."""
        done: list[tuple[Device, str]] = []
        now = self._clock.now()

        def apply(rows: Rows) -> bool:
            picked = pick(rows)
            for device_id, reason in picked:
                row = rows[device_id]
                _tombstone(row, reason, now)
                device = _device(row)
                if device is not None:
                    done.append((device, reason))
            return _prune(rows, now) or bool(picked)

        self._change(apply)
        for device, reason in done:
            self._served.pop(device.id, None)
            data = {"id": device.id, "reason": reason}
            if device.method.startswith(CHANNEL):  # no browser announces the end of a chat
                data |= {"method": device.method, "name": device.name}
            self._emit("device.revoked", data)
        return [device for device, _ in done]

    # -- public ----------------------------------------------------------------------------------

    def issue(
        self,
        identity: Identity,
        *,
        name: str,
        role: str,
        method: str,
        address: str = "",
        ua: str = "",
        lifetime: float | None = None,
    ) -> tuple[str, Device]:
        """A new device session: (token, device). The token is not kept anywhere. `lifetime`
        seconds, when given, shorten its absolute lifetime."""
        life = self._absolute if lifetime is None else min(max(lifetime, 0.0), self._absolute)
        if role not in ROLES:
            raise Refused("bad_request", "a device is an owner or a viewer")
        token = secrets.token_urlsafe(32)
        now = self._clock.now()
        row: dict[str, Any] = {}

        def apply(rows: Rows) -> bool:
            device_id = secrets.token_hex(4)
            while device_id in rows:
                device_id = secrets.token_hex(4)
            device = Device(
                id=device_id,
                name=clean_name(name) or "device",
                role=role,
                method=method,
                created=iso(now),
                last_seen=iso(now),
                expires_at=iso(now + life),
                last_address=address[:64],
                ua=ua[:200],
                subject=identity.subject,
                device_hint=identity.device_hint,
                x={"amr": list(identity.amr)},
            )
            _prune(rows, now)
            row.update(to_dict(device))
            rows[device_id] = {**row, "hash": digest(token)}
            return True

        self._change(apply)
        device = from_dict(Device, row)
        self._emit(
            "device.added",
            {"id": device.id, "name": device.name, "role": role, "method": method},
        )
        return token, device

    def lookup(self, token: str, *, address: str = "") -> Device | None:
        """The device of a cookie token, or None. An overdue device is revoked here."""
        if not token or len(token) > TOKEN_MAX:
            return None
        hashed = digest(token)
        rows, by_hash = self._load()
        device_id = by_hash.get(hashed)
        row = rows.get(device_id) if device_id else None
        if row is None or not _active(row):
            return None
        now = self._clock.now()
        if self._overdue(row, now):
            self._expire([device_id], keep_served=False)
            return None
        device = _device(row)
        if device is None:
            return None
        self._served[device.id] = self._clock.monotonic()
        if now - parse(device.last_seen) >= TOUCH_EVERY:
            return self._touch(device, address, now)
        return device

    def _touch(self, device: Device, address: str, now: float) -> Device | None:
        current: list[Device | None] = [None]

        def apply(rows: Rows) -> bool:
            row = rows.get(device.id)
            if row is None or not _active(row):
                return False  # revoked while we looked: stay refused
            due = now - parse(row.get("last_seen")) >= TOUCH_EVERY
            if due:
                row["last_seen"] = iso(now)
                if address:
                    row["last_address"] = address[:64]
            current[0] = _device(row)
            return due

        try:
            self._change(apply)
        except OSError as error:
            log.get("auth").warning("cannot record that a device was seen: %s", error)
            return device
        return current[0]

    def _expire(self, ids: list[str] | None, *, keep_served: bool) -> list[Device]:
        now = self._clock.now()

        def pick(rows: Rows) -> list[tuple[str, str]]:
            found = []
            for device_id in rows if ids is None else ids:
                row = rows.get(device_id)
                if row is None or not _active(row):
                    continue
                if keep_served and self._recently_served(device_id):
                    continue
                reason = self._overdue(row, now)
                if reason:
                    found.append((device_id, reason))
            return found

        return self._revoke(pick)

    def valid(self, device_id: str) -> bool:
        """Whether an open stream of this device may go on. Never writes."""
        row = self._load()[0].get(device_id)
        if row is None or not _active(row):
            return False
        reason = self._overdue(row, self._clock.now())
        return reason is None or (reason == "idle" and self._recently_served(device_id))

    def revoke(self, device_id: str, *, reason: str = "manual") -> Device:
        """Revoke one device; revoking a revoked one changes nothing. NotFound for unknown ids."""
        done = self._revoke(
            lambda rows: (
                [(device_id, reason)] if _active(rows.get(device_id, {"revoked_at": 1})) else []
            )
        )
        if done:
            return done[0]
        row = self._load()[0].get(device_id)
        device = _device(row) if row else None
        if device is None:
            raise NotFound("unknown device")
        return device

    def revoke_all(self, *, keep: str | None = None, reason: str = "mass") -> list[Device]:
        return self._revoke(
            lambda rows: [(i, reason) for i, r in rows.items() if i != keep and _active(r)]
        )

    def revoke_where(
        self,
        *,
        method: str,
        subject: str | None = None,
        device_hint: str | None = None,
        keep: str | None = None,
        reason: str = "method_removed",
    ) -> list[Device]:
        """Revoke the active devices of that method (and subject, and hint), but `keep`."""
        return self._revoke(
            lambda rows: [
                (i, reason)
                for i, r in rows.items()
                if i != keep
                and _active(r)
                and r.get("method") == method
                and (subject is None or r.get("subject") == subject)
                and (device_hint is None or r.get("device_hint") == device_hint)
            ]
        )

    def devices(self) -> list[Device]:
        """Active devices, newest first."""
        found = [_device(r) for r in self._load()[0].values() if _active(r)]
        return sorted((d for d in found if d), key=lambda d: parse(d.created), reverse=True)

    def revoked(self) -> list[Device]:
        """Devices revoked within the last 30 days, the latest first."""
        since = self._clock.now() - REVOKED_KEEP
        found = [_device(r) for r in self._load()[0].values() if not _active(r)]
        kept = [d for d in found if d and parse(d.revoked_at) >= since]
        return sorted(kept, key=lambda d: parse(d.revoked_at), reverse=True)

    def sweep(self) -> list[Device]:
        """Expire idle and too old devices and drop old revoked rows. Returns the expired."""
        now = self._clock.now()
        monotonic = self._clock.monotonic()
        for device_id, seen in list(self._served.items()):  # lookups run in other threads
            if monotonic - seen >= SERVED_KEEP:
                self._served.pop(device_id, None)
        rows = self._load()[0]
        due = any(
            self._overdue(r, now) and not self._recently_served(i)
            for i, r in rows.items()
            if _active(r)
        )
        stale = any(_stale(r, now) for r in rows.values())
        if not due and not stale:
            return []
        return self._expire(None, keep_served=True)


def cookie_name(instance: str, secure: bool) -> str:
    return f"__Host-actl_{instance}" if secure else f"actl_{instance}"


def set_cookie(name: str, token: str, *, secure: bool, max_age: int) -> str:
    """The value of a Set-Cookie header. Refuses anything that could add attributes."""
    if not COOKIE_NAME.match(name) or not COOKIE_VALUE.match(token):
        raise ValueError("not a cookie name or value")
    value = f"{name}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={int(max_age)}"
    return value + "; Secure" if secure else value


def clear_cookie(name: str, *, secure: bool) -> str:
    return set_cookie(name, "", secure=secure, max_age=0)


def marker_name(instance: str, secure: bool) -> str:
    """The cookie that says this browser signed out, so it is not signed in again by itself."""
    return f"__Host-actl_out_{instance}" if secure else f"actl_out_{instance}"
