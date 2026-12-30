import pytest

from agentctl_core.testing.web import exchange
from agentctl_core.web.http import Response
from agentctl_core.web.pipeline import headers


def _apply(response: Response, path: str = "/api/x") -> dict[str, str]:
    headers.stage(exchange(path=path), response)
    return response.headers


@pytest.mark.parametrize("status", [200, 204, 302, 401, 403, 404, 431, 500, 501, 504])
def test_every_answer_has_the_security_headers(status: int) -> None:
    found = _apply(Response(status))
    assert found["content-security-policy"].startswith("default-src 'none'; script-src 'self' ")
    assert "frame-ancestors 'none'" in found["content-security-policy"]
    assert found["x-content-type-options"] == "nosniff"
    assert found["referrer-policy"] == "no-referrer"
    assert found["cross-origin-opener-policy"] == "same-origin"
    assert found["x-frame-options"] == "DENY"
    assert found["permissions-policy"] == (
        "accelerometer=(), camera=(), display-capture=(), geolocation=(), gyroscope=(), hid=(), "
        "magnetometer=(), microphone=(), midi=(), serial=(), usb=(), xr-spatial-tracking=(), "
        "payment=(), publickey-credentials-get=(self), publickey-credentials-create=(self)"
    )
    assert "strict-transport-security" not in found
    assert found["cache-control"] == "no-store"


def test_the_page_nonce_is_used_and_not_sent() -> None:
    found = _apply(Response(headers={"x-actl-nonce": "n0nce"}), "/app/agents")
    assert "'nonce-n0nce'" in found["content-security-policy"]
    assert "x-actl-nonce" not in found
    assert found["content-security-policy"].count("'nonce-n0nce'") == 2


def test_nonces_differ() -> None:
    first, second = _apply(Response())[("content-security-policy")], _apply(Response())
    assert first != second["content-security-policy"]


def test_caching_outside_the_api_is_the_handlers() -> None:
    cached = {"cache-control": "private, max-age=31536000, immutable"}
    assert (
        _apply(Response(headers=dict(cached)), "/static/a.js")["cache-control"]
        == (cached["cache-control"])
    )
    assert "cache-control" not in _apply(Response(), "/about/licence")
    assert _apply(Response(headers=dict(cached)))["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("status", "closed"), [(408, True), (411, True), (413, True), (403, False)]
)
def test_unread_bodies_close_the_connection(status: int, closed: bool) -> None:
    assert (_apply(Response(status)).get("connection") == "close") is closed
