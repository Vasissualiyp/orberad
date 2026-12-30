import pytest

from agentctl_core.auth import csrf as tokens
from agentctl_core.kernel.contrib import Policy
from agentctl_core.testing.web import exchange
from agentctl_core.web.pipeline import csrf

ORIGIN = "http://127.0.0.1:8790"
GOOD = {"origin": ORIGIN, tokens.HEADER: tokens.token_for("t0ken")}


def _run(method: str, headers: dict, *, token: str | None = "t0ken", policy: Policy | None = None):
    ex = exchange(method, headers=headers, policy=policy)
    ex.origin, ex.token = ORIGIN, token
    return csrf.stage(ex)


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_reading_needs_nothing(method: str) -> None:
    assert _run(method, {}) is None


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {tokens.HEADER: GOOD[tokens.HEADER]},
        {**GOOD, "origin": "http://evil.example.com"},
        {**GOOD, "origin": "null"},
        {**GOOD, "sec-fetch-site": "cross-site"},
        {"origin": ORIGIN},
        {"origin": ORIGIN, tokens.HEADER: "0" * 32},
    ],
)
def test_refusals(headers: dict) -> None:
    response = _run("POST", headers)
    assert response.status == 403 and b'"csrf"' in response.body


def test_the_right_request_passes() -> None:
    assert _run("POST", GOOD) is None


def test_public_routes_need_the_origin_only() -> None:
    public = Policy(role="public")
    assert _run("POST", {"origin": ORIGIN}, policy=public) is None
    assert _run("POST", {}, policy=public).status == 403


def test_a_route_may_opt_out() -> None:
    assert _run("POST", {}, policy=Policy(csrf=False)) is None
