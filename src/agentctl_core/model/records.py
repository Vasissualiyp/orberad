"""The record store: one JSON file per agent, every write journaled.

The hook entry imports this module on every harness event, so it stays light.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from agentctl_core.kernel import log, redact
from agentctl_core.kernel.clock import Clock, SystemClock, iso, parse
from agentctl_core.kernel.errors import NotFound, Refused, StoreError
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model import ids, state
from agentctl_core.model.card import known_title
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.state import advance
from agentctl_core.model.types import STATES, STORE_FIELDS, Agent, Event, Patch

# How long a deleted key stays refused: long enough for any late hook or screen read.
TOMBSTONE_S = 24 * 3600.0


class RecordStore:
    def __init__(
        self,
        paths: Paths,
        *,
        host: str,
        journal: Journal | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.paths, self.host, self.journal = paths, host, journal
        self.clock = clock or SystemClock()
        self._reported: set[str] = set()

    # -- reading

    def get(self, key: str) -> Agent | None:
        if not ids.valid_key(key):
            return None
        return self._decode(key, self._store(key).read())

    def all(self) -> list[Agent]:
        found = []
        for path in sorted(self.paths.records_dir.glob("*.json")):
            try:
                rec = self.get(path.stem)
            except (StoreError, OSError) as error:
                self._report(path.stem, error)
                continue
            if rec is not None:
                found.append(rec)
        return found

    # -- writing

    def create(self, rec: Agent) -> Agent:
        if not ids.valid_key(rec.key):
            raise Refused("bad_request", f"invalid agent key: {rec.key!r}")
        if rec.state not in STATES:
            raise ValueError(f"invalid state: {rec.state!r}")
        now = self._now()
        rec = replace(
            state.merge(rec, {}),
            state_since=rec.state_since or now,
            last_event_at=rec.last_event_at or now,
        )
        store = self._store(rec.key)
        with store.lock():
            if "key" in store.read():
                raise Refused("bad_request", f"agent {rec.key} exists already")
            written = self._write(store, rec)
            what = {"kind": rec.kind, "cwd": rec.cwd, "model": rec.model, "origin": rec.origin}
            what["to"] = written.state  # the state it begins in: the start of its lane
            what |= _titled(written)
            self._journal("agent.added", written, written.source, what)
        return written

    def apply(self, key: str, patch: Patch, *, source: str) -> Agent | None:
        if not ids.valid_key(key):
            return None
        if patch.reviving:
            self.untombstone(key)
        # Checked before locking so that a stray hook leaves no lock file behind.
        if not self._path(key).exists():
            return None
        store = self._store(key)
        with store.lock():
            if not patch.reviving and self.tombstoned(key):
                return None
            old = self._decode(key, store.read())
            new = state.apply(old, patch, now=self._now(), source=source)
            if new is None:
                return None
            written = self._write(store, new)
            self._journal_change(old, written, source, patch.event)
        return written

    def set_fields(self, key: str, fields: Mapping[str, Any], *, source: str) -> Agent:
        """A surface sets fields, user fields included. No harness rules apply."""
        _check_fields(fields)
        store = self._store(self._existing(key))
        with store.lock():
            old = self._require(key, store)
            new = replace(state.merge(old, fields), source=source)
            if new.mark is not None and not state.mark_holds(new):
                new = replace(new, mark=None)
            written = self._write(store, new)
            self._journal_change(old, written, source, "fields")
        return written

    def set_state(
        self,
        key: str,
        state: str,
        *,
        source: str,
        event: str,
        fields: Mapping[str, Any] | None = None,
        expect_since: str | None = None,
        reviving: bool = False,
    ) -> Agent:
        """Move the record to `state`. With `expect_since` only while its state is still the one
        entered then, and out of `dead` only with `reviving`: both are decided under the lock."""
        _check_fields(fields or {})
        if state not in STATES:
            raise ValueError(f"invalid state: {state!r}")
        store = self._store(self._existing(key))
        with store.lock():
            old = self._require(key, store)
            if expect_since is not None and expect_since != old.state_since:
                raise Refused(
                    "stale",
                    "the agent has moved on",
                    state=old.state,
                    state_since=old.state_since,
                )
            if old.state == "dead" and state != "dead" and not reviving:
                raise Refused("dead", "the agent is dead")
            written = self._write(
                store, advance(old, state, fields or {}, now=self._now(), source=source)
            )
            self._journal_change(old, written, source, event)
        return written

    def remove(self, key: str) -> None:
        if not ids.valid_key(key) or not self._path(key).exists():
            return
        store = self._store(key)
        with store.lock():
            old = self._decode(key, store.read())
            existed = self._path(key).exists()
            store.remove()
            if existed and old is not None:
                self._journal("agent.removed", old, old.source, _titled(old))

    # -- tombstones

    def tombstone(self, key: str) -> None:
        now = self._now()

        def add(data: dict) -> dict:
            items = self._live(data.get("items"))
            return {**data, "items": {**items, key: now}}

        self._tombstones().update(add)

    def untombstone(self, key: str) -> None:
        if key not in (self._tombstones().read().get("items") or {}):
            return

        def drop(data: dict) -> dict:
            items = self._live(data.get("items"))
            items.pop(key, None)
            return {**data, "items": items}

        self._tombstones().update(drop)

    def tombstoned(self, key: str) -> bool:
        return key in self._live(self._tombstones().read().get("items"))

    def _live(self, items: Any) -> dict[str, str]:
        if not isinstance(items, dict):
            return {}
        limit = self.clock.now() - TOMBSTONE_S
        return {k: v for k, v in items.items() if isinstance(v, str) and parse(v) > limit}

    def _tombstones(self) -> JsonStore:
        return JsonStore(self.paths.state_dir / "tombstones.json", clock=self.clock)

    # -- helpers

    def _path(self, key: str) -> Path:
        return self.paths.records_dir / f"{key}.json"

    def _store(self, key: str) -> JsonStore:
        return JsonStore(self._path(key), clock=self.clock)

    def _now(self) -> str:
        return iso(clock=self.clock)

    def _existing(self, key: str) -> str:
        if not ids.valid_key(key) or not self._path(key).exists():
            raise NotFound(f"no agent {key}")
        return key

    def _require(self, key: str, store: JsonStore) -> Agent:
        rec = self._decode(key, store.read())
        if rec is None:
            raise NotFound(f"no agent {key}")
        return rec

    def _decode(self, key: str, data: dict) -> Agent | None:
        if "key" not in data:
            return None
        try:
            rec = from_dict(Agent, data)
            if rec.key != key:
                raise ValueError(f"holds the record of {rec.key!r}")
        except ValueError as error:
            self._report(key, error)
            return None
        return rec

    def _report(self, key: str, error: Exception) -> None:
        if key not in self._reported:
            self._reported.add(key)
            log.get("records").warning("skipping record %s: %s", key, error)

    def _write(self, store: JsonStore, rec: Agent) -> Agent:
        # Through the codec first: a field of the wrong type must never reach the disk,
        # where it would make the record unreadable.
        data = to_dict(from_dict(Agent, to_dict(rec)))
        stored = store.update(lambda _current: data)
        return from_dict(Agent, stored)

    def _journal_change(self, old: Agent, new: Agent, source: str, event: str) -> None:
        extra = {"event": event[:100]}
        if old.state != new.state:
            extra.update({"from": old.state, "to": new.state})
        self._journal("agent.changed", new, source, extra)

    def _journal(
        self, name: str, rec: Agent, source: str, extra: Mapping[str, Any] | None = None
    ) -> None:
        if self.journal is None:
            return
        data = {"key": rec.key, "rev": rec.rev, **(extra or {})}
        scope = ids.ref(rec.host, rec.key)
        self.journal.append(Event(name=name, data=data, scope=scope, ts=self._now(), origin=source))


def _titled(rec: Agent) -> dict[str, str]:
    """{"title"} for the journal, which outlives the record, when the agent has one."""
    title = redact.text(known_title(rec))
    return {"title": title} if title else {}


def _check_fields(fields: Mapping[str, Any]) -> None:
    refused = sorted(set(fields) & ({*STORE_FIELDS, "state"}))
    if refused:
        raise Refused("bad_request", f"these fields cannot be set: {', '.join(refused)}")
