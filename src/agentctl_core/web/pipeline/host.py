"""Stage 2: the Host header must name this server, which stops DNS rebinding.

It also fixes the request's origin, the only value an Origin header may have. A proven proxy or
`tailscale serve` request has the origin of `web.public_url`. On a loopback
listener the loopback names are taken with any port: a page elsewhere cannot make a browser send
them, and an SSH forward from another local port then works. A page of another local server names
its own port in Origin, so its requests still fail.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from agentctl_core.web.http import Response

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Exchange

LOOPBACK = ("localhost", "127.0.0.1", "::1")
_HOST = re.compile(r"(\[[0-9a-f:.]+\]|[a-z0-9_.-]+)(?::(\d{1,5}))?\Z")
_DEFAULT_PORT = {"http": 80, "https": 443}
_PORT_MAX = 65535


def split(value: str) -> tuple[str, int | None] | None:
    """("name", port or None) of a Host value, lower-case, without brackets; None if not one."""
    found = _HOST.match(value.lower())
    if not found:
        return None
    port = int(found[2]) if found[2] else None
    if port is not None and not 0 < port <= _PORT_MAX:
        return None
    return found[1].strip("[]"), port


def _public(url: str) -> tuple[str, str, int] | None:
    """(scheme, name, port) of web.public_url."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORT or not parts.hostname:
        return None
    return parts.scheme, parts.hostname, port or _DEFAULT_PORT[parts.scheme]


def _netloc(scheme: str, name: str, port: int) -> str:
    netloc = f"[{name}]" if ":" in name else name
    return netloc if port == _DEFAULT_PORT[scheme] else f"{netloc}:{port}"


def origin_of(
    value: str,
    *,
    port: int,
    own: str,
    unix: bool,
    public_url: str | None,
    tls: bool = False,
) -> str | None:
    """The origin of a request with this Host value, or None when it is not ours.

    `own` and `port` are the listener's address; a unix socket has neither. A listener that
    speaks TLS itself has only https origins.
    """
    parsed = split(value)
    if parsed is None:
        return None
    name, given = parsed
    public = _public(public_url) if public_url else None
    if public:
        scheme, host, wanted = public
        ours = scheme == "https" or not tls
        if ours and name == host and (given or _DEFAULT_PORT[scheme]) == wanted:
            return f"{scheme}://{_netloc(scheme, host, wanted)}"
    scheme = "https" if tls else "http"
    here = name in LOOPBACK and (unix or own in LOOPBACK)
    if here or (name == own and (given or _DEFAULT_PORT[scheme]) == port):
        return f"{scheme}://{_netloc(scheme, name, given or _DEFAULT_PORT[scheme])}"
    return None


def proxied_origin(
    headers: Mapping[str, str], public_url: str | None, *, serve: bool
) -> str | None:
    """The origin of a proven proxy request: public_url's, when the proxy names its host.

    `tailscale serve` sends "Host: localhost" to a socket, so only X-Forwarded-Host counts there,
    and the browser must have used https.
    """
    public = _public(public_url) if public_url else None
    if not public:
        return None
    scheme, host, wanted = public
    if serve and (scheme != "https" or headers.get("x-forwarded-proto") != "https"):
        return None
    named = ("x-forwarded-host",) if serve else ("host", "x-forwarded-host")
    for value in (headers.get(n, "") for n in named):
        name, given = split(value) or ("", None)
        if serve:
            given = given or _DEFAULT_PORT[scheme]
        # A proxy may leave the port out ("$host" in nginx); browsers are held to it by Origin.
        if name == host and given in (wanted, None):
            return f"{scheme}://{_netloc(scheme, host, wanted)}"
    return None


def stage(ex: Exchange) -> Response | None:
    listener = ex.scope.listener
    host = ex.headers.get("host", "")
    serve = ex.trust == "tailscale" and bool(listener.unix)
    if serve or ex.trust == "proxy":
        origin = proxied_origin(ex.headers, ex.app.public_url, serve=serve)
        host = ex.headers.get("x-forwarded-host", host)
    else:
        origin = origin_of(
            host,
            port=listener.port,
            own=listener.host,
            unix=bool(listener.unix),
            public_url=ex.app.public_url,
            tls=listener.tls,
        )
    if origin is None:
        if ex.app.auth:
            ex.app.auth.note_bad_host(host, ex.app.clock.now())
        return Response.error(421, "this server does not answer to that host", "bad_host")
    ex.origin = origin
    return None
