"""A password, with an authenticator code and recovery codes (<state>/auth/password.json).

Guessing is slowed per client address and over all clients, in memory, before anything is hashed.
The delays are read by this provider alone: they never block another sign-in method.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import itertools
import math
import secrets
import threading
import unicodedata
from collections import Counter, OrderedDict, deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import client_key, private_dir, totp
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.types import Availability, Identity, LoginContext, Subject
from agentctl_core.kernel.clock import Clock, SystemClock, iso
from agentctl_core.kernel.errors import Denied, RateLimited, Refused
from agentctl_core.kernel.store import JsonStore

if TYPE_CHECKING:
    from agentctl_core.kernel.paths import Paths

MIN_LENGTH, MAX_LENGTH = 12, 1024  # code points after NFKC
RAW_MAX = 4 * MAX_LENGTH  # longer input is not normalised at all
PREFIX = "scrypt$17$8$1$"  # the only parameters accepted: n = 2^17, r = 8, p = 1
MAXMEM = 160 * 1024 * 1024  # scrypt needs a little more than 128 MiB
SLOTS = threading.BoundedSemaphore(2)  # hashes at once, about 260 MiB
SLOT_WAIT = 5.0
FREE_TRIES = 4  # per client, within FORGET seconds
FIRST_DELAY, LONGEST_DELAY, FORGET = 30.0, 3600.0, 86400.0
CLIENTS_MAX = 10_000
GLOBAL_TRIES, GLOBAL_WINDOW, GLOBAL_DELAY = 100, 600.0, 60.0
PENDING_TTL, PENDING_TRIES = 600.0, 5

_COMMON = """123456789012 1234567890123 123412341234 123123123123 112233445566 121212121212
    000000000000 111111111111 password1234 password12345 password123456 passwordpassword
    password1111 password2024 password2025 password2026 passw0rd1234 p@ssw0rd1234 p@ssword1234
    qwertyuiopas qwertyuiop12 qwerty123456 qwertyqwerty 1qaz2wsx3edc 1q2w3e4r5t6y asdfghjkl123
    asdfasdfasdf zxcvbnm12345 iloveyou1234 iloveyouforever welcome12345 welcome123456
    letmein12345 administrator adminadmin12 changeme1234 changemeplease monkey123456
    dragon123456 football1234 baseball1234 sunshine1234 princess1234 trustno1trustno1
    abc123abc123 abcd12345678 correcthorsebatterystaple agentctl-core agentctlagentctl"""
COMMON = frozenset(_COMMON.split())

OFF_PLAIN = "Passwords are off on plain HTTP: they would travel in clear."
NOT_SET = "No password is set."
NEEDS_CODE = "On a server reachable from the internet a password needs an authenticator code"


normalise = functools.partial(unicodedata.normalize, "NFKC")


def _sequence(text: str) -> bool:
    """One run of ascending or descending digits (9 then 0 goes on) or letters."""
    digits = text.isascii() and text.isdigit()
    ring = 10 if digits else 0x110000
    steps = {(ord(b) - ord(a)) % ring for a, b in itertools.pairwise(text)}
    return (digits or text.isalpha()) and steps in ({1}, {ring - 1})


def _derive(password: str, salt: bytes) -> bytes:
    data = password.encode("utf-8", "surrogatepass")  # JSON can carry a lone surrogate
    return hashlib.scrypt(data, salt=salt, n=2**17, r=8, p=1, maxmem=MAXMEM, dklen=32)


@contextmanager
def _slot() -> Iterator[None]:
    if not SLOTS.acquire(timeout=SLOT_WAIT):
        raise RateLimited(int(SLOT_WAIT))
    try:
        yield
    finally:
        SLOTS.release()


def _hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    with _slot():
        key = _derive(password, salt)
    return PREFIX + f"{base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}"


def _parse(stored: object) -> tuple[bytes, bytes] | None:
    if not isinstance(stored, str) or not stored.startswith(PREFIX):
        return None
    try:
        salt, key = stored[len(PREFIX) :].split("$")
        return base64.b64decode(salt, validate=True), base64.b64decode(key, validate=True)
    except ValueError:
        return None


class _Delays:
    """Failed tries per client and over all clients. Reset by a restart."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._failed: OrderedDict[str, deque[float]] = OrderedDict()
        self._until: dict[str, float] = {}
        self._running: Counter[str] = Counter()
        self._all: deque[float] = deque(maxlen=1000)
        self._all_until = 0.0

    def enter(self, key: str) -> None:
        """Start a try, or refuse it. Tries still running count as failed."""
        with self._lock:
            now = self._clock.monotonic()
            left = max(self._until.get(key, 0.0), self._all_until) - now
            if left > 0:
                raise RateLimited(math.ceil(left))
            failed = sum(now - t < FORGET for t in self._failed.get(key, ()))
            if self._running[key] and failed + self._running[key] > FREE_TRIES:
                raise RateLimited(1)
            self._running[key] += 1

    def leave(self, key: str) -> None:
        with self._lock:
            self._running[key] -= 1
            self._running += Counter()  # drops the zeros

    def fail(self, key: str) -> None:
        with self._lock:
            now = self._clock.monotonic()
            times = self._failed.setdefault(key, deque(maxlen=32))
            self._failed.move_to_end(key)
            times.append(now)
            count = sum(now - t < FORGET for t in times)
            if count > FREE_TRIES:
                delay = FIRST_DELAY * 2 ** (count - FREE_TRIES - 1)
                self._until[key] = now + min(delay, LONGEST_DELAY)
            if len(self._failed) > CLIENTS_MAX:
                self._until.pop(self._failed.popitem(last=False)[0], None)
            self._all.append(now)
            if sum(now - t < GLOBAL_WINDOW for t in self._all) > GLOBAL_TRIES:
                self._all_until = now + GLOBAL_DELAY

    def succeed(self, key: str) -> None:
        with self._lock:
            self._failed.pop(key, None)
            self._until.pop(key, None)


def _rows(codes: list[str]) -> list[dict[str, Any]]:
    return [{"h": totp.recovery_hash(code), "used_at": None} for code in codes]


class PasswordProvider:
    id = "password"
    label = "Password"
    kind = "credential"
    needs = frozenset({"secure_context"})
    settings: Mapping[str, Any] = {"type": "object", "properties": {}}

    def __init__(self, paths: Paths, clock: Clock | None = None) -> None:
        self._paths = paths
        self._clock = clock or SystemClock()
        self._store = JsonStore(paths.auth_dir / "password.json", default=dict, clock=self._clock)
        self._audit = Audit(paths, clock=self._clock)
        self._delays = _Delays(self._clock)
        self._lock = threading.Lock()  # guards the one pending enrolment
        self._pending: dict[str, Any] | None = None
        self._fresh: list[str] = []
        self._dummy = (secrets.token_bytes(16), secrets.token_bytes(32))  # when none is set

    def available(self, ctx: LoginContext) -> Availability:
        data = self._store.read() if ctx.secure else {}
        if not data.get("hash"):
            return Availability(False, NOT_SET if ctx.secure else OFF_PLAIN)
        if ctx.exposure == "public" and not data.get("totp"):
            return Availability(False, f"{NEEDS_CODE}: actl web login add totp.")
        return Availability(True)

    def verify(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity:
        if body.get("purpose") not in ("login", "step_up") or not ctx.secure:
            raise Denied("unavailable")
        key = client_key(ctx.client)
        self._delays.enter(key)  # before any hashing
        try:
            found = self._check(ctx, body)
            self._delays.succeed(key)
            return found
        except Denied:
            self._delays.fail(key)
            raise
        finally:
            self._delays.leave(key)

    def begin(self, ctx: LoginContext, body: Mapping[str, Any]) -> dict[str, Any]:
        """Only an enrolment has a first step: the new password is checked and hashed now."""
        if body.get("purpose") != "enrol":
            return {}
        password, mode = body.get("password"), body.get("totp")
        if not ctx.secure or not isinstance(password, str):
            raise Denied("malformed" if ctx.secure else "insecure")
        if mode not in ("keep", "new", "off"):
            raise Refused("bad_request", 'totp must be "keep", "new" or "off"')
        if mode == "off" and ctx.exposure == "public":
            raise Refused("bad_request", f"{NEEDS_CODE}.")
        hashed = _hash(self.check(password))
        if mode == "keep" and not self._store.read().get("totp"):
            mode = "new"
        secret = totp.new_secret() if mode == "new" else None
        bound, until = (ctx.public_origin, ctx.rp_id), self._clock.now() + PENDING_TTL
        with self._lock:
            self._pending = {"hash": hashed, "mode": mode, "secret": secret, "fails": 0}
            self._pending |= {"for": bound, "until": until}
        if secret is None:
            return {}
        return {"secret": secret, "otpauth": totp.uri(secret, f"owner@{ctx.rp_id}")}

    def enrol(self, ctx: LoginContext, body: Mapping[str, Any]) -> Subject:
        with self._lock:
            pending, now = self._pending, self._clock.now()
            if not pending or now >= pending["until"]:
                self._pending = None
                raise Denied("challenge")
            if pending["for"] != (ctx.public_origin, ctx.rp_id):
                raise Denied("challenge")
            secret, step = pending["secret"], None
            if secret:
                step = totp.match(secret, body.get("otp"), now, -1)
                if step is None:
                    pending["fails"] += 1
                    if pending["fails"] >= PENDING_TRIES:
                        self._pending = None
                    raise Denied("otp")
            required = ctx.exposure == "public"
            self._fresh = self._write(pending["hash"], pending["mode"], secret, step, required)
            self._pending = None
        return Subject(self.id, "owner", self.label)

    def take_recovery_codes(self) -> list[str]:
        """The recovery codes the last enrolment made, once: they are shown then and never again."""
        with self._lock:
            codes, self._fresh = self._fresh, []
        return codes

    def forget(self, subject: Subject) -> None:
        self._pending = None
        self._change(lambda data: data.update(hash=None, set_at=None, totp=None, recovery=[]))

    def state(self) -> dict[str, Any]:
        """{"set", "set_at", "totp", "recovery_left"}"""
        data = self._store.read()
        return {
            "set": bool(data.get("hash")),
            "set_at": data.get("set_at"),
            "totp": bool(data.get("totp")),
            "recovery_left": sum(not r.get("used_at") for r in data.get("recovery") or []),
        }

    def check(self, password: str) -> str:
        """The password as it is hashed; Refused when it may not be set."""
        if len(password) <= RAW_MAX:
            password = normalise(password)
        if len(password) > MAX_LENGTH:
            raise Refused("bad_request", f"Use at most {MAX_LENGTH} characters.")
        if len(password) < MIN_LENGTH:
            raise Refused("bad_request", f"Use at least {MIN_LENGTH} characters.")
        low = password.lower()
        if low in COMMON or len(set(low)) == 1 or _sequence(low):
            raise Refused("bad_request", "That password is too easy to guess.")
        return password

    def set_password(self, password: str, *, totp: str, otp: str | None = None) -> dict[str, Any]:
        """The command line's way to set it. `totp` is "keep", "off" or a new authenticator
        secret, which `otp` must be a code of."""
        password = self.check(password)
        secret = None if totp in ("keep", "off") else totp
        step = None if secret is None else self._confirm(secret, otp)
        codes = self._write(_hash(password), "new" if secret else totp, secret, step, False)
        return {"recovery": codes, "totp": self.state()["totp"]}

    def add_totp(self, secret: str, otp: str) -> list[str]:
        """Turn the authenticator code on for the password that is set; new recovery codes."""
        return self._write(None, "new", secret, self._confirm(secret, otp), False)

    def new_recovery_codes(self) -> list[str]:
        """10 codes "XXXXX-XXXXX"; replaces all."""
        codes = totp.recovery_codes()

        def apply(data: dict[str, Any]) -> None:
            if not data.get("totp"):
                raise Refused("bad_request", "the authenticator code is not on")
            data["recovery"] = _rows(codes)

        self._change(apply)
        return codes

    def remove_totp(self) -> None:
        """Whether this leaves a method that counts is for the caller to check."""
        self._change(lambda data: data.update(totp=None, recovery=[]))

    def _change(self, fn: Any) -> None:
        """Run `fn` on the file's content under its lock and write it; an exception writes
        nothing."""
        private_dir(self._paths.auth_dir)

        def apply(data: dict[str, Any]) -> dict[str, Any]:
            fn(data)
            return data

        self._store.update(apply)

    def _confirm(self, secret: str, otp: str | None) -> int:
        step = totp.match(secret, otp or "", self._clock.now(), -1)
        if step is None:
            raise Refused("bad_request", "That code is not right. Check the time on your phone.")
        return step

    def _write(
        self, hashed: str | None, mode: str, secret: str | None, step: int | None, required: bool
    ) -> list[str]:
        """One write of the password (None: keep the one that is set) and its second factor."""
        codes = totp.recovery_codes() if secret else []

        def apply(data: dict[str, Any]) -> None:
            now = iso(self._clock.now())
            if secret:
                data["totp"] = {"secret": secret, "confirmed_at": now, "last_step": step}
                data["recovery"] = _rows(codes)
            elif mode == "off":
                data["totp"], data["recovery"] = None, []
            if required and not data.get("totp"):
                raise Refused("bad_request", "a password needs an authenticator code here")
            if hashed:
                data["hash"], data["set_at"] = hashed, now
            elif not data.get("hash"):
                raise Refused("bad_request", "set a password first: actl web login add password")

        self._change(apply)
        return codes

    def _check(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity:
        password = body.get("password")
        if not isinstance(password, str):
            raise Denied("malformed")
        if len(password) > RAW_MAX or len(password := normalise(password)) > MAX_LENGTH:
            raise Denied("too_long")
        stored = self._store.read().get("hash")
        salt, key = _parse(stored) or self._dummy
        with _slot():
            right = hmac.compare_digest(_derive(password, salt), key)
        if not stored:
            raise Denied("no_password")
        amr, used_recovery = self._use(ctx, body, stored, right)
        if used_recovery:
            self._audit.write("login.recovery_used", result="ok", address=ctx.client)
        return Identity(self.id, "owner", amr=amr, label=self.label)

    def _use(
        self, ctx: LoginContext, body: Mapping[str, Any], stored: str, right: bool
    ) -> tuple[tuple[str, ...], bool]:
        """Judge the second factor and use it up, in one step under the file lock, so that no
        code works twice. Everything is judged before deciding."""
        found: list[tuple[tuple[str, ...], bool]] = []

        def apply(data: dict[str, Any]) -> dict[str, Any] | None:
            if data.get("hash") != stored:
                return None  # changed while we were hashing
            second = data.get("totp")
            if not second:
                if right and ctx.exposure != "public":
                    found.append((("pwd",), False))
                return None
            otp, recovery = body.get("otp") or None, body.get("recovery") or None
            now = self._clock.now()
            step = totp.match(second["secret"], otp, now, second.get("last_step", -1))
            wanted, hit = totp.recovery_hash(recovery), None
            for row in data.get("recovery") or []:  # all of them, no early exit
                if hmac.compare_digest(row["h"], wanted) and not row.get("used_at"):
                    hit = row
            one = (otp is None) != (recovery is None)
            if not (right and one and (step if otp else hit) is not None):
                return None
            if otp:
                second["last_step"] = step
            else:
                hit["used_at"] = iso(now)
            found.append((("pwd", "otp"), not otp))
            return data

        private_dir(self._paths.auth_dir)
        self._store.update(apply)
        if not found:
            raise Denied("bad_password")
        return found[0]
