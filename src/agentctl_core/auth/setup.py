"""Setup mode: one browser adds the first sign-in method. Memory only (10.8)."""

from __future__ import annotations

import hmac
import secrets
import threading

from agentctl_core.auth import clean_name, digest, pairing
from agentctl_core.auth.types import PAIR_ALPHABET, Device
from agentctl_core.kernel.clock import Clock, iso


def setup_cookie_name(instance: str, secure: bool) -> str:
    return f"__Host-actl_setup_{instance}" if secure else f"actl_setup_{instance}"


class SetupState:
    code: str  # "ABCD-EFGH", shown once on the terminal
    until: float
    state: str  # "waiting" | "paired" | "done" | "expired" | "aborted"
    allowed: tuple[str, ...]  # the providers that may be enrolled
    totp_required: bool

    def __init__(
        self, *, clock: Clock, ttl: float = 900.0, allowed: tuple[str, ...], totp_required: bool
    ) -> None:
        self._clock = clock
        symbols = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(pairing.CODE_LENGTH))
        self.code = f"{symbols[:4]}-{symbols[4:]}"
        self.ttl = ttl  # the whole time, which a countdown never shows more of
        self.until = clock.now() + ttl
        self._deadline = clock.monotonic() + ttl  # a clock set back must not keep setup open
        self.state = "waiting"
        self.allowed = allowed
        self.totp_required = totp_required
        self._lock = threading.Lock()
        self._fails = 0
        self._token = ""  # the digest of the setup token; "" when there is none
        self._device: Device | None = None

    def redeem(self, code: str, *, name: str | None = None) -> str | None:
        """A setup token for the one browser, whose device gets `name`; None for a wrong code."""
        given = pairing._normalise(code).encode("utf-8", "surrogatepass")
        with self._lock:
            state = self._tick()
            if state not in ("waiting", "paired"):
                return None
            right = hmac.compare_digest(given, pairing._normalise(self.code).encode())
            if not right or state != "waiting":  # the code works once
                self._fails += 1
                if self._fails >= pairing.MAX_FAILS:
                    self._end("aborted")
                return None
            token = secrets.token_urlsafe(32)
            self._token = digest(token)
            now = iso(self._clock.now())
            self._device = Device(
                id="setup",
                name=clean_name(name) or "device",
                role="owner",
                method="setup",
                created=now,
                last_seen=now,
                expires_at=iso(self.until),
            )
            self.state = "paired"
            return token

    def lookup(self, token: str) -> Device | None:
        """Device(id="setup", role="owner", method="setup", ...) while paired."""
        with self._lock:
            if self._tick() != "paired" or not hmac.compare_digest(digest(token), self._token):
                return None
            return self._device

    def finish(self) -> None:
        """After the first enrolment: state done, token dropped."""
        with self._lock:
            if self._tick() == "paired":
                self._end("done")

    def tick(self) -> str:
        """Moves waiting and paired to expired after `until`; returns the state."""
        with self._lock:
            return self._tick()

    def _tick(self) -> str:
        over = self._clock.now() >= self.until or self._clock.monotonic() >= self._deadline
        if self.state in ("waiting", "paired") and over:
            self._end("expired")
        return self.state

    def _end(self, state: str) -> None:
        self.state, self._token, self._device = state, "", None
