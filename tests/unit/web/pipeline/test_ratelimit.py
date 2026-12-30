from types import SimpleNamespace

import pytest

from agentctl_core.auth.ratelimit import RateLimiter
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.contrib import Policy
from agentctl_core.testing.web import exchange, fake_context
from agentctl_core.web.http import Response
from agentctl_core.web.pipeline import ratelimit


def _context(**limits: int):
    clock = FakeClock()
    return fake_context(clock=clock, limiter=RateLimiter(limits, clock=clock))


def test_posts_and_the_route_category_count() -> None:
    context = _context(post=10, kill=1)
    policy = Policy(rate="kill")
    assert ratelimit.stage(exchange("POST", policy=policy, context=context)) is None
    response = ratelimit.stage(exchange("POST", policy=policy, context=context))
    assert response.status == 429 and response.headers["retry-after"] == "60"
    assert b'"rate"' in response.body
    context.clock.advance(61)
    assert ratelimit.stage(exchange("POST", policy=policy, context=context)) is None


def test_a_route_with_its_own_rate_leaves_the_general_one_alone() -> None:
    context = _context(post=1, watch=2)
    policy = Policy(rate="watch", own_rate=True)
    for _ in range(2):
        assert ratelimit.stage(exchange("POST", policy=policy, context=context)) is None
    assert ratelimit.stage(exchange("POST", policy=policy, context=context)).status == 429
    assert ratelimit.stage(exchange("POST", context=context)) is None


def test_reads_count_only_for_their_category() -> None:
    context = _context(post=1, outbox=1)
    for _ in range(5):
        assert ratelimit.stage(exchange("GET", context=context)) is None
    policy = Policy(rate="outbox")
    assert ratelimit.stage(exchange("GET", policy=policy, context=context)) is None
    assert ratelimit.stage(exchange("GET", policy=policy, context=context)).status == 429


def test_the_key_is_the_device_else_the_address() -> None:
    context = _context(post=1)
    first = exchange("POST", context=context)
    first.client = "127.0.0.1"
    assert ratelimit.stage(first) is None
    other = exchange("POST", context=context)
    other.client = "127.0.0.1"
    other.device = SimpleNamespace(id="abcd1234")
    assert ratelimit.stage(other) is None


def test_failed_logins_block_the_next_attempt() -> None:
    context = _context(post=100, authfail=2)
    shared = exchange(context=context).scope.shared

    def attempt(status: int) -> Response | None:
        ex = exchange("POST", path="/login/x/verify", context=context)
        object.__setattr__(ex.scope, "shared", shared)
        ex.client, ex.admitted = "127.0.0.1", True
        refused = ratelimit.stage(ex)
        if refused is None:
            ratelimit.after(ex, Response(status))
        return refused

    assert [attempt(403) for _ in range(3)] == [None, None, None]
    assert attempt(200).status == 429
    context.clock.advance(31)
    assert attempt(200) is None


def test_successful_logins_do_not_count() -> None:
    context = _context(post=100, authfail=1)
    for _ in range(5):
        ex = exchange("POST", path="/login/pair", context=context)
        ex.admitted = True
        ratelimit.after(ex, Response(200))
    assert context.limiter.allow(ex.client, ["authfail"])[0]


def _login_context(**limits: int):
    context = _context(**limits)
    known = ("password", "passkey")
    context.points = SimpleNamespace(get=lambda point, key: key if key in known else None)
    return context


def _attempt(context, shared, path: str, *, client: str = "192.0.2.7", status: int = 403,
             rate: str = "authfail", device: str | None = None):  # fmt: skip
    ex = exchange("POST", path=path, context=context, policy=Policy(rate=rate))
    object.__setattr__(ex.scope, "shared", shared)
    ex.client, ex.admitted = client, True
    ex.device = SimpleNamespace(id=device) if device else None
    refused = ratelimit.stage(ex)
    if refused is None:
        ratelimit.after(ex, Response(status))
        return status
    return refused.status


def test_failed_passwords_never_block_passkeys_or_pairing() -> None:
    context = _login_context(post=30, authfail=30, pair=10)
    shared = exchange(context=context).scope.shared
    seen = [_attempt(context, shared, "/login/password/verify") for _ in range(30)]
    assert seen[0] == 403 and seen[-1] == 429
    assert _attempt(context, shared, "/login/pair", rate="pair", status=200) == 200
    assert _attempt(context, shared, "/login/passkey/verify", status=200) == 200
    assert _attempt(context, shared, "/login/password/begin", status=200) == 429


@pytest.mark.parametrize(
    "path", ["/login/pair", "/login/setup", "/login/password/verify", "/api/login/step-up"]
)
def test_every_login_path_is_blocked_after_too_many_failures(path: str) -> None:
    context = _login_context(post=100, authfail=2, pair=100)
    shared = exchange(context=context).scope.shared
    assert [_attempt(context, shared, path, rate="pair") for _ in range(4)] == [403] * 3 + [429]
    context.clock.advance(31)
    assert _attempt(context, shared, path, rate="pair", status=200) == 200


def test_step_up_shares_one_count_over_its_two_paths_whoever_is_signed_in() -> None:
    context = _login_context(post=100, authfail=100, pair=100)
    context.limiter = RateLimiter({"post": 100, "authfail": 2}, clock=context.clock)
    shared = exchange(context=context).scope.shared
    paths = ("/api/login/step-up/begin", "/api/login/step-up")
    for number, path in enumerate(paths):
        assert _attempt(context, shared, path, status=200, device=f"d{number}") == 200
    assert _attempt(context, shared, paths[1], device="d9") == 429


def test_names_nobody_knows_share_one_count() -> None:
    context = _login_context(post=1000, authfail=2)
    shared = exchange(context=context).scope.shared
    seen = [_attempt(context, shared, f"/login/made-up-{n}/verify") for n in range(6)]
    assert seen[-1] == 429
    assert _attempt(context, shared, "/login/passkey/verify", status=200) == 200


def test_one_ipv6_network_is_one_client() -> None:
    context = _login_context(post=100, authfail=2)
    shared = exchange(context=context).scope.shared
    path = "/login/password/verify"
    seen = [_attempt(context, shared, path, client=f"2001:db8:1:2::{n}") for n in range(1, 6)]
    assert seen[-1] == 429
    assert _attempt(context, shared, path, client="2001:db8:1:3::1") == 403
    first, second = exchange("POST", context=context), exchange("POST", context=context)
    context.limiter = RateLimiter({"post": 1}, clock=context.clock)
    first.client, second.client = "2001:db8:9:9::1", "2001:db8:9:9::2"
    assert ratelimit.stage(first) is None
    assert ratelimit.stage(second).status == 429


def test_other_posts_are_not_login_attempts() -> None:
    context = _login_context(post=100, authfail=1)
    for path in ("/api/login/unblock", "/api/pair", "/login"):
        ex = exchange("POST", path=path, context=context)
        ex.admitted = True
        for _ in range(3):
            ratelimit.after(ex, Response(403))
        assert ratelimit.stage(ex) is None
