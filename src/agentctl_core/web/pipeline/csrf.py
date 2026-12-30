"""Stage 6: a request that changes something must come from this site's own pages."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentctl_core.auth import csrf
from agentctl_core.kernel.errors import Denied
from agentctl_core.web.http import Response

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Exchange


def stage(ex: Exchange) -> Response | None:
    policy = ex.route.policy
    if not policy.csrf:
        return None
    # A public route is what a signed-out page posts to: it has no token to send. Neither does
    # the login page in setup mode. Origin is still checked for both.
    setup = ex.device is not None and ex.device.id == "setup"
    token = None if policy.role == "public" or setup else ex.token
    try:
        csrf.check(method=ex.method, headers=ex.headers, session_token=token, origin=ex.origin)
    except Denied:
        return Response.error(403, "the request did not come from this site", "csrf")
    return None
