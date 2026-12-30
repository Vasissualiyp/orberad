"""Authenticator codes (RFC 6238: SHA1, 6 digits, 30 s) and recovery codes."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from urllib.parse import quote

from agentctl_core.auth import digest
from agentctl_core.auth.pairing import _normalise
from agentctl_core.auth.types import PAIR_ALPHABET

PERIOD = 30
DIGITS = 6
SECRET_BYTES = 20
RECOVERY_CODES = 10
CODE = re.compile(r"[0-9]{6}")  # ASCII digits only: \d would take other scripts'


def new_secret() -> str:
    """20 random bytes, base32 without padding."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii").rstrip("=")


def uri(secret: str, account: str, issuer: str = "agentctl-core") -> str:
    """The otpauth:// link an authenticator app reads."""
    name = quote(issuer, safe="")
    return (
        f"otpauth://totp/{name}:{quote(account, safe='@')}?secret={secret}&issuer={name}"
        f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD}"
    )


def at(secret: str, step: int) -> str:
    """The code of one 30 s step."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    mac = hmac.new(key, step.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = int.from_bytes(mac[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{number % 10**DIGITS:0{DIGITS}d}"


def match(secret: str, code: str, now: float, last_step: int) -> int | None:
    """The step within one of now, later than `last_step`, that `code` belongs to."""
    if not isinstance(code, str) or not CODE.fullmatch(code):
        return None
    current, found = int(now // PERIOD), None
    for step in (current - 1, current, current + 1):  # all three, no early exit
        if hmac.compare_digest(at(secret, step), code) and step > last_step:
            found = step
    return found


def _half() -> str:
    return "".join(secrets.choice(PAIR_ALPHABET) for _ in range(5))


def recovery_codes() -> list[str]:
    """10 codes "XXXXX-XXXXX"."""
    return [f"{_half()}-{_half()}" for _ in range(RECOVERY_CODES)]


def recovery_hash(code: str) -> str:
    return digest(_normalise(code))
