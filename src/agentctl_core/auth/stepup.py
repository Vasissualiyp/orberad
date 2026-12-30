"""Proofs that it is the owner at the keyboard, per device (<state>/auth/stepup.json).

A proof lasts `window` seconds. The command line can give a one-time code that a signed-in
device exchanges for a proof; wrong codes lock that for a while.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import digest, private_dir
from agentctl_core.auth.pairing import _normalise
from agentctl_core.auth.types import PAIR_ALPHABET
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import JsonStore

if TYPE_CHECKING:
    from agentctl_core.kernel.paths import Paths

MIN_WINDOW = 60.0
CODE_LENGTH = 8
CODE_TTL = 300.0
MAX_CODES = 3
MAX_FAILS = 5
FAIL_WINDOW = 300.0
LOCK_FOR = 900.0


def _number(value: Any) -> float:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _current(entries: Any, key: str, now: float, longest: float) -> dict[str, Any]:
    """The entries of a table that have not run out, nor end later than they can (a clock set
    back would stretch them)."""
    if not isinstance(entries, dict):
        return {}
    return {
        name: entry
        for name, entry in entries.items()
        if isinstance(entry, dict) and now < _number(entry.get(key)) <= now + longest
    }


class StepUp:
    def __init__(self, paths: Paths, *, clock: Clock | None = None, window: float = 600.0) -> None:
        self._clock = clock or SystemClock()
        self.window = self._window = max(MIN_WINDOW, window)  # seconds a proof lasts
        self._directory = paths.auth_dir
        self._store = JsonStore(paths.auth_dir / "stepup.json", clock=self._clock)

    @contextmanager
    def _state(self) -> Iterator[dict[str, Any]]:
        """The file under its lock, without what has run out; changes are saved on exit."""
        private_dir(self._directory)
        with self._store.lock():
            data = self._store.read()
            now = self._clock.now()
            fails = data.get("fails")
            until = _number(data.get("locked_until"))
            if until and until <= now:
                fails = []  # a lock that ran out starts a fresh count
            state = {
                "proofs": _current(data.get("proofs"), "until", now, self._window),
                "codes": _current(data.get("codes"), "expires", now, CODE_TTL),
                "fails": [
                    t
                    for t in (fails if isinstance(fails, list) else [])
                    if now - _number(t) < FAIL_WINDOW
                ],
                "locked_until": until if until > now else None,
            }
            before = {key: data.get(key) for key in state}
            yield state
            if state != before:
                self._store.write(state)

    def prove(self, device_id: str, method: str) -> float:
        """Record a proof now; returns its end (epoch seconds)."""
        with self._state() as state:
            until = self._clock.now() + self._window
            state["proofs"][device_id] = {"until": until, "method": method}
        return until

    def fresh(self, device_id: str) -> float | None:
        """The end of a valid proof, or None."""
        proofs = self._store.read().get("proofs")
        entry = _current(proofs, "until", self._clock.now(), self._window)
        return entry[device_id]["until"] if device_id in entry else None

    def forget(self, device_id: str) -> None:
        with self._state() as state:
            state["proofs"].pop(device_id, None)

    def new_code(self) -> tuple[str, float]:
        """("ABCD-EFGH", expires_at); Refused("busy") with 3 outstanding or while locked."""
        refusal = ""
        with self._state() as state:
            if state["locked_until"]:
                refusal = "step-up codes are locked after too many wrong ones"
            elif len(state["codes"]) >= MAX_CODES:
                refusal = "too many step-up codes are waiting to be used"
            else:
                code = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(CODE_LENGTH))
                expires = self._clock.now() + CODE_TTL
                state["codes"][digest(code)] = {"expires": expires}
        if refusal:
            raise Refused("busy", refusal)
        return f"{code[:4]}-{code[4:]}", expires

    def redeem(self, code: str) -> bool:
        """Single use; wrong, expired and locked look the same."""
        normal = _normalise(code)
        hashed = digest(normal).encode()
        right = False
        with self._state() as state:
            hit = None
            for stored in state["codes"]:  # compare with all of them, no early exit
                if hmac.compare_digest(stored.encode(), hashed):
                    hit = stored
            if state["locked_until"]:
                pass
            elif hit is not None and len(normal) == CODE_LENGTH:
                del state["codes"][hit]
                state["fails"] = []
                right = True
            else:
                now = self._clock.now()
                state["fails"].append(now)
                if len(state["fails"]) >= MAX_FAILS:
                    state["locked_until"] = now + LOCK_FOR
                    state["codes"] = {}
        return right
