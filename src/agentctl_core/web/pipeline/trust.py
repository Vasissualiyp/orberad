"""Where a request came from, proven before any forwarded or identity header is read.

A listener with trust "tailscale" or "proxy" is believed only when its proof holds (section 10.10
of docs/interfaces.md); otherwise the request is handled as on a listener with trust "none".
"""

from __future__ import annotations

import hmac
import ipaddress
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from agentctl_core.auth.exposure import TAILNET_V4, TAILNET_V6, claims_identity
from agentctl_core.auth.types import LoginContext

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Scope

SECRET_HEADER = "x-actl-proxy-secret"  # noqa: S105 - the name, not a secret
FUNNEL_HEADER = "tailscale-funnel-request"
SERVE_HEADERS = ("tailscale-user-login", "tailscale-user-name")
MAX_ENTRIES = 20
MAX_CHARS = 1000
LOOPBACK = ("localhost", "127.0.0.1", "::1")

Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def normal(name: str) -> str:
    """A header name as a gateway may read it: "_" and "-" are the same."""
    return name.replace("_", "-")


def duplicated(scope: Scope) -> bool:
    """Whether a header that names the client or the user came more than once."""
    proxy = scope.listener.proxy
    listed = proxy.identity_headers if proxy else ()
    return any(
        claims_identity(name) or name in ("host", SECRET_HEADER) or name in listed
        for name in scope.repeated
    )


def funnel(scope: Scope) -> bool:
    """A request from the open internet through `tailscale funnel`, whoever says so."""
    return any(normal(name) == FUNNEL_HEADER for name in scope.headers)


def parse_address(text: str) -> Address | None:
    """An IP address, an IPv4-mapped one as IPv4; None for anything else, zones included."""
    if "%" in text:
        return None
    try:
        found = ipaddress.ip_address(text)
    except ValueError:
        return None
    mapped = getattr(found, "ipv4_mapped", None)
    return mapped or found


def forwarded_for(value: str | None) -> list[Address] | None:
    """The addresses of one X-Forwarded-For line; None when it is not only addresses."""
    if value is None:
        return []
    if len(value) > MAX_CHARS:
        return None
    parts = value.split(",")
    if len(parts) > MAX_ENTRIES:
        return None
    found = [parse_address(part.strip()) for part in parts]
    return None if None in found else [a for a in found if a is not None]


def in_tailnet(address: Address) -> bool:
    return address in TAILNET_V4 or address in TAILNET_V6


def _proven(scope: Scope) -> bool:
    listener = scope.listener
    peer = parse_address(scope.peer.partition("%")[0])
    if listener.trust == "tailscale":
        if listener.unix:
            # Configuration never lists the owner's own uid: every agent runs as that user.
            return scope.peer_uid is not None and scope.peer_uid in listener.peers
        # A connection from this machine's own address would be looked up as this machine's
        # user, who is the owner: any local process could make one.
        return listener.tls and peer is not None and peer != parse_address(listener.host)
    proof = listener.proxy
    if listener.trust != "proxy" or proof is None:
        return False
    if listener.unix:
        return True  # only the owner (and a configured group) can reach the socket
    if not proof.secret or not proof.peers:
        return False
    sent = scope.headers.get(SECRET_HEADER, "").encode("latin-1", "replace")
    right = hmac.compare_digest(sent, proof.secret)
    return right and peer is not None and any(peer in network for network in proof.peers)


def level(scope: Scope) -> str:
    """The trust of this request: its listener's when proven, else "none"."""
    return scope.listener.trust if _proven(scope) else "none"


def login_context(ex: Any) -> LoginContext:
    """What a login provider is told, from an Exchange or a Request past the client stage."""
    parts = urlsplit(ex.origin)
    host = parts.hostname or "localhost"
    auth = ex.app.auth
    headers: Mapping[str, str] = {k: v for k, v in ex.headers.items() if claims_identity(k)}
    return LoginContext(
        public_origin=ex.origin,
        secure=parts.scheme == "https" or host in LOOPBACK,
        rp_id="" if parse_address(host) else host,
        listener=ex.listener,
        trust=ex.trust,
        client=ex.client,
        user_agent=ex.headers.get("user-agent", "")[:200],
        exposure=auth.plan.cls if auth else "local",
        instance=ex.app.instance,
        headers=headers,
        client_port=ex.client_port,
    )
