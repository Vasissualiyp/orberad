"""One-time pairing codes, with a global lockout against guessing."""

from __future__ import annotations

import hmac
import re
import secrets
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import ROLES, clean_name, digest, private_dir
from agentctl_core.auth.types import PAIR_ALPHABET, PairCode, PairGrant
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import JsonStore

if TYPE_CHECKING:
    from agentctl_core.kernel.paths import Paths

CODE_LENGTH = 8
INPUT_MAX = 64  # longer input is not a mistyped code
MAX_FAILS = 100
DEFAULT_NAME = "device"  # what a code is called when nobody named it
FAIL_WINDOW = 300.0
LOCK_FOR = 900.0
SEPARATORS = re.compile(r"[\s-]+")


def _number(value: Any) -> float:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _normalise(code: object) -> str:
    if not isinstance(code, str) or len(code) > INPUT_MAX:
        return ""
    return SEPARATORS.sub("", code).upper()


class _State:
    """Both files as read under the lock; `save` writes back what changed."""

    def __init__(
        self, codes: dict[str, Any], locks: dict[str, Any], now: float, ttl: float
    ) -> None:
        stored = codes.get("codes", {})
        # A code that ends later than a new one would was made before the clock was set back.
        self.codes = {
            h: e
            for h, e in stored.items()
            if isinstance(e, dict) and now < _number(e.get("expires")) <= now + ttl
        }
        fails = [t for t in locks.get("fails", []) if now - _number(t) < FAIL_WINDOW]
        until = _number(locks.get("locked_until"))
        self.locked_until = until if until > now else None
        if until and not self.locked_until:
            fails = []  # a lock that ran out starts a fresh count
        self.fails: list[float] = fails


class Pairing:
    """<state>/auth/pairing.json and auth/locks.json; with a `kind` (a channel's id),
    pairing-<kind>.json and locks-<kind>.json, a set of codes and a lock of its own."""

    def __init__(
        self,
        paths: Paths,
        *,
        clock: Clock | None = None,
        ttl: float = 300.0,
        kind: str = "",
        max_fails: int | None = None,  # None: MAX_FAILS
    ) -> None:
        self._clock = clock or SystemClock()
        self._ttl = ttl
        self._max_fails = max_fails
        self._directory = paths.auth_dir
        suffix = f"-{kind}" if kind else ""
        self._codes = JsonStore(
            paths.auth_dir / f"pairing{suffix}.json",
            default=lambda: {"codes": {}},
            clock=self._clock,
        )
        self._locks = JsonStore(
            paths.auth_dir / f"locks{suffix}.json",
            default=lambda: {"fails": [], "locked_until": None},
            clock=self._clock,
        )

    @contextmanager
    def _state(self) -> Iterator[_State]:
        """Both files under one lock, expired codes dropped; changes are saved on exit."""
        private_dir(self._directory)
        with self._locks.lock():
            state = _State(self._codes.read(), self._locks.read(), self._clock.now(), self._ttl)
            yield state
            self._save(state)

    def _save(self, state: _State) -> None:
        def codes(data: dict[str, Any]) -> dict[str, Any] | None:
            if data.get("codes", {}) == state.codes:
                return None
            return {**data, "codes": state.codes}

        def locks(data: dict[str, Any]) -> dict[str, Any] | None:
            new = {"fails": state.fails, "locked_until": state.locked_until}
            if (data.get("fails", []), data.get("locked_until")) == tuple(new.values()):
                return None
            return {**data, **new}

        self._codes.update(codes)
        self._locks.update(locks)

    def create(
        self,
        *,
        name: str = DEFAULT_NAME,
        role: str = "owner",
        by: str | None = None,
        limit: int | None = None,
    ) -> PairCode:
        """A new code, to be shown once. Refused while locked or when `limit` codes wait."""
        if role not in ROLES:
            raise Refused("bad_request", "a device is an owner or a viewer")
        name = clean_name(name) or DEFAULT_NAME
        refusal = ""
        with self._state() as state:
            if state.locked_until:
                refusal = "pairing is locked after too many wrong codes"
            elif limit is not None and len(state.codes) >= limit:
                refusal = "too many pairing codes are waiting to be used"
            else:
                code = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(CODE_LENGTH))
                now = self._clock.now()
                expires = now + self._ttl
                state.codes[digest(code)] = {
                    "name": name,
                    "role": role,
                    "by": by,
                    "created": now,
                    "expires": expires,
                }
        if refusal:
            raise Refused("busy", refusal)
        return PairCode(code=code, expires_at=expires, name=name, role=role)

    def redeem(self, code: str) -> PairGrant | None:
        """Use a code up. None for wrong, expired, used, malformed and locked alike."""
        normal = _normalise(code)
        hashed = digest(normal)
        grant = None
        with self._state() as state:
            hit = None
            for stored in state.codes:  # compare with all of them, no early exit
                if hmac.compare_digest(stored.encode(), hashed.encode()):
                    hit = stored
            if state.locked_until:
                pass
            elif hit is not None and len(normal) == CODE_LENGTH:
                entry = state.codes.pop(hit)
                state.fails = []
                role = entry.get("role")
                grant = PairGrant(
                    name=str(entry.get("name") or DEFAULT_NAME),
                    role=role if role in ROLES else "viewer",
                    by=entry.get("by"),
                )
            elif state.codes:  # with no code to guess, a try cannot succeed and is not counted
                now = self._clock.now()
                state.fails.append(now)
                if len(state.fails) >= (self._max_fails or MAX_FAILS):
                    state.locked_until = now + LOCK_FOR
                    state.codes = {}
        return grant

    def status(self) -> dict[str, Any]:
        with self._state() as state:
            return {
                "locked": state.locked_until is not None,
                "until": state.locked_until,
                "outstanding": len(state.codes),
                "fails": len(state.fails),
            }

    def cancel(self, by: Collection[str]) -> None:
        """Delete the waiting codes that these devices made."""
        with self._state() as state:
            state.codes = {h: e for h, e in state.codes.items() if e.get("by") not in by}

    def unlock(self) -> None:
        """End a lock at once. The codes deleted by it stay deleted."""
        with self._state() as state:
            state.locked_until = None
            state.fails = []


def link(base: str, code: str) -> str:
    """The pairing link; the code is in the fragment, which browsers never send to a server."""
    return f"{base.rstrip('/')}/login#pair={code}"
