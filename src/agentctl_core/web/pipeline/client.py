"""Stage 3: the client's address, and which claims about the caller are believed.

The socket says who is calling. Forwarded and identity headers are read only from a proven
listener (see `trust`) and never reach a handler otherwise.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentctl_core.auth.exposure import claims_identity
from agentctl_core.web.http import Response

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Exchange


def stage(ex: Exchange) -> Response | None:
    from agentctl_core.web.pipeline import trust  # trust asks claims_identity

    listener = ex.scope.listener
    ex.client = ex.scope.peer
    kept: tuple[str, ...] = ()
    if listener.trust == "proxy" and ex.trust != "proxy":
        return Response.error(403, "this request did not come from the proxy", "untrusted")
    if ex.trust == "proxy":
        chain = trust.forwarded_for(ex.headers.get("x-forwarded-for"))
        hops = listener.proxy.hops
        if chain is None or not 1 <= hops <= len(chain):
            return _bad_chain()
        ex.client = str(chain[-hops])
        kept = listener.proxy.identity_headers
    elif ex.trust == "tailscale" and listener.unix:
        chain = trust.forwarded_for(ex.headers.get("x-forwarded-for"))
        if chain is None or len(chain) != 1 or not trust.in_tailnet(chain[0]):
            return _bad_chain()
        ex.client = str(chain[0])
        kept = trust.SERVE_HEADERS
    elif ex.trust == "tailscale":
        ex.client_port = ex.scope.peer_port

    def dropped(name: str) -> bool:
        plain = trust.normal(name)
        # What a proxy says about the request itself has been used by now, listed or not.
        if plain in ("forwarded", "x-real-ip", trust.SECRET_HEADER):
            return True
        if plain.startswith("x-forwarded-"):
            return True
        return name not in kept and claims_identity(name)

    ex.headers = {k: v for k, v in ex.headers.items() if not dropped(k)}
    return None


def _bad_chain() -> Response:
    return Response.error(400, "bad X-Forwarded-For", "bad_request")
