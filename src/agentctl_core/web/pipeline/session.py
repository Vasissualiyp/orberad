"""Stage 5: the device session of the cookie. Without one only public routes answer.

In setup mode only the routes marked for it answer, and only the setup cookie counts there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentctl_core.auth.sessions import cookie_name
from agentctl_core.auth.setup import setup_cookie_name
from agentctl_core.web.http import Response

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Exchange


def cookie(header: str, name: str) -> str | None:
    """The value of one cookie of a Cookie header."""
    for part in header.split(";"):
        key, found, value = part.strip().partition("=")
        if found and key == name:
            return value
    return None


def stage(ex: Exchange) -> Response | None:
    setup = ex.app.auth.setup if ex.app.auth else None
    if setup is not None and setup.state == "done":
        setup = None  # the server is about to drop it
    if setup is not None and not ex.route.policy.setup_ok:
        return Response.error(503, "this server is being set up", "setup")
    secure = ex.origin.startswith("https://")
    named = setup_cookie_name if setup is not None else cookie_name
    token = cookie(ex.headers.get("cookie", ""), named(ex.app.instance, secure))
    if token:
        if setup is not None:
            ex.device = setup.lookup(token)
        else:
            ex.device = ex.app.sessions.lookup(token, address=ex.client)
        ex.token = token if ex.device else None
    if ex.device or ex.route.policy.role == "public":
        return None
    if ex.method == "GET" and not ex.scope.path.startswith("/api/"):
        return Response(302, content_type="text/plain", headers={"location": "/login"})
    return Response.error(401, "sign in first", "auth")
