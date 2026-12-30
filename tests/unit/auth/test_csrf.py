from __future__ import annotations

import hashlib
import hmac

import pytest

from agentctl_core.auth import csrf
from agentctl_core.kernel.errors import Denied

ORIGIN = "https://box1.example.com"
TOKEN = "session-token"


def headers(**extra: str) -> dict[str, str]:
    return {"origin": ORIGIN, csrf.HEADER: csrf.token_for(TOKEN), **extra}


def refused(sent: dict[str, str], session: str | None = TOKEN) -> str:
    with pytest.raises(Denied) as denied:
        csrf.check(method="POST", headers=sent, session_token=session, origin=ORIGIN)
    return denied.value.code


def test_token_derivation() -> None:
    key = hashlib.sha256(TOKEN.encode()).digest()
    assert csrf.token_for(TOKEN) == hmac.new(key, b"actl-csrf", "sha256").hexdigest()[:32]


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "get"])
def test_safe_methods_pass(method) -> None:
    csrf.check(method=method, headers={}, session_token=TOKEN, origin=ORIGIN)


def test_correct_request_passes() -> None:
    csrf.check(method="POST", headers=headers(), session_token=TOKEN, origin=ORIGIN)
    capital = {"Origin": ORIGIN, "X-Actl-Csrf": csrf.token_for(TOKEN)}
    csrf.check(method="DELETE", headers=capital, session_token=TOKEN, origin=ORIGIN)


def test_refusals() -> None:
    assert refused(headers(**{"sec-fetch-site": "cross-site"})) == "cross_site"
    assert refused({csrf.HEADER: csrf.token_for(TOKEN)}) == "origin_missing"
    for wrong in ("null", ORIGIN + "/", ORIGIN + ".example.org", "http://box1.example.com"):
        assert refused(headers(origin=wrong)) == "origin_bad"
    assert refused({"origin": ORIGIN}) == "csrf_missing"
    assert refused(headers(**{csrf.HEADER: csrf.token_for("other")})) == "csrf_bad"
    assert refused(headers(**{csrf.HEADER: "é\udcff"})) == "csrf_bad"


def test_login_requests_check_origin_and_fetch_only() -> None:
    csrf.check(method="POST", headers={"origin": ORIGIN}, session_token=None, origin=ORIGIN)
    assert refused({}, None) == "origin_missing"
    assert refused({"origin": ORIGIN, "sec-fetch-site": "cross-site"}, None) == "cross_site"


def test_compare_is_constant_time(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(hmac, "compare_digest", lambda a, b: calls.append(1) or a == b)
    csrf.check(method="POST", headers=headers(), session_token=TOKEN, origin=ORIGIN)
    assert calls
