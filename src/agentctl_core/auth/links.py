"""Linked chats in the session store: devices without a token (contract 10.11)."""

from __future__ import annotations

import secrets
from typing import Any

from agentctl_core.auth import CHANNEL, clean_name
from agentctl_core.auth.sessions import (
    TOUCH_EVERY,
    Rows,
    SessionStore,
    _active,
    _device,
    _prune,
    _tombstone,
)
from agentctl_core.auth.types import Device
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.model.codec import from_dict, to_dict


def _of(row: dict[str, Any] | None, method: str, subject: str | None) -> bool:
    """Whether `row` is an active device of `method` (and of `subject`, when one is given)."""
    if row is None or not _active(row) or row.get("method") != method:
        return False
    return subject is None or row.get("subject") == subject


class LinkStore(SessionStore):
    """The session store with what a person channel needs of it."""

    def link(
        self, channel: str, subject: str, *, name: str, answers: bool, by: str | None
    ) -> Device | None:
        """A chat linked through `channel`: a device without a token, so `lookup` never finds
        it. An active link of the same chat ends with it ("replaced"). None when the device
        `by`, which made the code, is not active any more."""
        method = CHANNEL + channel
        now = self._clock.now()
        row: dict[str, Any] = {}
        replaced: list[Device] = []

        def apply(rows: Rows) -> bool:
            maker = rows.get(by) if by else None
            if by and not (maker and _active(maker) and not self._overdue(maker, now)):
                return False
            for old in rows.values():
                if _of(old, method, subject):
                    _tombstone(old, "replaced", now)
                    if found := _device(old):
                        replaced.append(found)
            device_id = secrets.token_hex(4)
            while device_id in rows:
                device_id = secrets.token_hex(4)
            device = Device(
                id=device_id,
                name=clean_name(name) or "chat",
                role="owner",
                method=method,
                created=iso(now),
                last_seen=iso(now),
                expires_at=iso(now + self._absolute),
                subject=subject,
                x={"answers": answers, "by": by},
            )
            _prune(rows, now)
            row.update(to_dict(device))
            rows[device_id] = dict(row)
            return True

        self._change(apply)
        for old in replaced:
            data = {"id": old.id, "reason": "replaced", "method": method, "name": old.name}
            self._emit("device.revoked", data)
        if not row:
            return None
        device = from_dict(Device, row)
        added = {"id": device.id, "name": device.name, "role": "owner", "method": method}
        self._emit("device.added", added | {"answers": answers})
        return device

    def fresh(self, device_id: str, *, method: str, subject: str | None = None) -> Device | None:
        """The active, not overdue device of `method` (and `subject`), read from the disk now.
        Nothing is written."""
        row = self._store.read().get("devices", {}).get(device_id)
        if not isinstance(row, dict) or not _of(row, method, subject):
            return None
        return None if self._overdue(row, self._clock.now()) else _device(row)

    def use(self, device_id: str, *, method: str, subject: str) -> Device | None:
        """`fresh` for a device that was just used: it counts as seen (the 10 minute rule), and
        an overdue one is expired."""
        row = self._store.read().get("devices", {}).get(device_id)
        if not isinstance(row, dict) or not _of(row, method, subject):
            return None
        now = self._clock.now()
        if self._overdue(row, now):
            self._expire([device_id], keep_served=False)
            return None
        device = _device(row)
        if device is None or now - parse(device.last_seen) < TOUCH_EVERY:
            return device
        return self._touch(device, "", now)
