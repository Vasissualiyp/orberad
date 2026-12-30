"""Stage 1: which listener received the request, and how far it is trusted.

Two things are refused here on every listener, proven or not: a repeated header that names the
client or the user, and a request that says it came through `tailscale funnel`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentctl_core.web.http import Response
from agentctl_core.web.pipeline import trust

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Exchange


def stage(ex: Exchange) -> Response | None:
    ex.listener = ex.scope.listener.tag
    if trust.duplicated(ex.scope):
        message = "a header that names the client or the user is repeated"
        return Response.error(400, message, "bad_request")
    if trust.funnel(ex.scope):
        return Response.error(
            403, "requests from the internet through Funnel are refused", "funnel"
        )
    ex.trust = trust.level(ex.scope)
    return None
