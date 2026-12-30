"""Stage 8: request rates, per device, or per client address without a session.

Every request but a read counts against "post", so that one allowance covers what a person
does. A route with `own_rate` does not: it is for what the page sends by itself.

Failed logins also count against "authfail"; a client that used it up is refused before the
next attempt reaches the handler. On the login paths both are counted per client and sign-in
method, so failed passwords from a shared address never block its passkeys or pairing. An IPv6
client is its /64.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from agentctl_core.auth import client_key
from agentctl_core.web.http import Response

if TYPE_CHECKING:
    from agentctl_core.kernel.clock import Clock
    from agentctl_core.web.pipeline.run import Exchange

SAFE = ("GET", "HEAD")
MAX_BLOCKED = 1000


class LoginFailures:
    """Clients that failed too often, until when."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._until: dict[str, float] = {}

    def wait(self, client: str, clock: Clock) -> int:
        with self._lock:
            left = self._until.get(client, 0.0) - clock.monotonic()
            if left <= 0:
                self._until.pop(client, None)
                return 0
            return int(left) + 1

    def block(self, client: str, seconds: int, clock: Clock) -> None:
        with self._lock:
            if len(self._until) >= MAX_BLOCKED:
                self._until.pop(next(iter(self._until)))
            self._until[client] = clock.monotonic() + seconds


def _method(ex: Exchange) -> str | None:
    """The sign-in method a request tries, or None when it is not a login."""
    if ex.method in SAFE:
        return None
    parts = ex.scope.path.split("/")[1:]
    if parts[:3] == ["api", "login", "step-up"]:
        return "step_up"
    if parts[:1] != ["login"] or len(parts) < 2:
        return None
    if len(parts) == 2 and parts[1] in ("pair", "setup"):
        return parts[1]
    # The name is the client's choice: unknown ones share a key, so that they cannot be used to
    # get fresh counts or to push real blocks out of the list.
    points = getattr(ex.app, "points", None)
    known = points is not None and points.get("core.login_providers", parts[1]) is not None
    return parts[1] if known else "other"


def _refused(wait: int) -> Response:
    response = Response.error(429, f"too many requests, retry in {wait} s", "rate")
    response.headers["retry-after"] = str(wait)
    return response


def stage(ex: Exchange) -> Response | None:
    client = client_key(ex.client)
    method = _method(ex)
    login = f"{client}|{method}" if method else None
    if login and (wait := ex.scope.shared.failures.wait(login, ex.app.clock)):
        return _refused(wait)
    policy = ex.route.policy
    categories = [] if ex.method in SAFE or policy.own_rate else ["post"]
    if policy.rate and policy.rate not in categories:
        categories.append(policy.rate)
    if not categories:
        return None
    # On a login path the route's own rate is counted per client and method.
    if login and (rate := ex.route.policy.rate) and rate != "post":
        ok, wait = ex.app.limiter.allow(login, [rate])
        if not ok:
            return _refused(wait)
        categories.remove(rate)
    ok, wait = ex.app.limiter.allow(ex.device.id if ex.device else client, categories)
    return None if ok else _refused(wait)


def after(ex: Exchange, response: Response) -> None:
    """Count a failed login against the client and method."""
    if not ex.admitted or response.status not in (401, 403):
        return
    method = _method(ex)
    if method is None:
        return
    login = f"{client_key(ex.client)}|{method}"
    ok, wait = ex.app.limiter.allow(login, ["authfail"])
    if not ok:
        ex.scope.shared.failures.block(login, wait, ex.app.clock)
