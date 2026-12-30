"""Cross-site request checks: Fetch metadata, Origin, and a token bound to the session."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping

from agentctl_core.kernel.errors import Denied

HEADER = "x-actl-csrf"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def token_for(session_token: str) -> str:
    """The CSRF token of a session: derived, so nothing more is stored."""
    key = hashlib.sha256(session_token.encode("utf-8", "surrogatepass")).digest()
    return hmac.new(key, b"actl-csrf", hashlib.sha256).hexdigest()[:32]


def check(
    *, method: str, headers: Mapping[str, str], session_token: str | None, origin: str
) -> None:
    """Raise Denied unless the request may change state. `session_token` is None at login."""
    if method.upper() in SAFE_METHODS:
        return
    sent = {name.lower(): value for name, value in headers.items()}
    if sent.get("sec-fetch-site", "").strip().lower() == "cross-site":
        raise Denied("cross_site")
    claimed = sent.get("origin")
    if not claimed:
        raise Denied("origin_missing")
    if claimed != origin:
        raise Denied("origin_bad")
    if session_token is None:
        return
    token = sent.get(HEADER)
    if not token:
        raise Denied("csrf_missing")
    expected = token_for(session_token).encode()
    if not hmac.compare_digest(token.encode("utf-8", "surrogatepass"), expected):
        raise Denied("csrf_bad")
