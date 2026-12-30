"""The request pipeline: every request passes the same stages in the same order.

listener, host, client, limits, (routing), session, csrf, role, ratelimit, stepup, handler,
audit, headers. A stage answers with a Response to refuse the request, or None to let it go on.
Audit and headers see every answer.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from ipaddress import IPv4Network, IPv6Network
from typing import TYPE_CHECKING, Any

from agentctl_core.auth.types import Device
from agentctl_core.kernel.contrib import Route
from agentctl_core.model.types import Actor
from agentctl_core.web import bodies
from agentctl_core.web.http import Response
from agentctl_core.web.pipeline import (
    audit,
    client,
    csrf,
    handler,
    headers,
    host,
    limits,
    listener,
    ratelimit,
    role,
    session,
    stepup,
)

if TYPE_CHECKING:
    from agentctl_core.web.context import AppContext


@dataclass(frozen=True)
class ProxyProof:
    """What a trust "proxy" listener checks and keeps. A unix socket is its own proof: there
    `secret` and `peers` are empty. Over TCP both must be set, and a request must match both."""

    secret: bytes = field(default=b"", repr=False)
    peers: tuple[IPv4Network | IPv6Network, ...] = ()
    hops: int = 1
    identity_headers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Listener:
    """Where a request arrived. `port` is 0 and `host` empty for a unix socket."""

    tag: str
    trust: str
    host: str
    port: int
    unix: str = ""
    tls: bool = False  # the listener speaks HTTPS itself
    peers: tuple[int, ...] = ()  # trust "tailscale" on a unix socket: the uids of the daemon
    proxy: Any = None  # ProxyProof for every trust "proxy" listener, else None


@dataclass
class Shared:
    """What the requests of one server share besides the AppContext."""

    executor: ThreadPoolExecutor
    body_timeout: float = 30.0
    streams: limits.StreamSlots = field(default_factory=limits.StreamSlots)
    failures: ratelimit.LoginFailures = field(default_factory=ratelimit.LoginFailures)
    closing: threading.Event = field(default_factory=threading.Event)
    pumps: set[asyncio.Task[None]] = field(default_factory=set)  # tasks writing a stream


@dataclass(frozen=True)
class Scope:
    """What the adapter read from the connection, before anything is trusted."""

    method: str
    path: str  # percent-decoded once and checked; "" when it was refused
    query: str
    headers: dict[str, str]  # lower-case names, duplicates joined
    header_count: int
    header_bytes: int
    peer: str
    listener: Listener
    shared: Shared
    # names of headers sent more than once, lower-case with _ as -; cookie is left out
    repeated: frozenset[str] = frozenset()
    peer_uid: int | None = None  # SO_PEERCRED of a unix socket's client
    peer_port: int = 0  # the port of a TCP client


@dataclass(frozen=True)
class Match:
    """The answer of the route table: a route, or status 404 or 405."""

    route: Route | None = None
    params: dict[str, str] = field(default_factory=dict)
    status: int = 0
    allow: tuple[str, ...] = ()


@dataclass
class Exchange:
    """One request on its way: what the stages have established so far."""

    scope: Scope
    match: Match
    body: bodies.BodyReader
    app: AppContext
    actor: Actor
    headers: dict[str, str]
    listener: str = ""
    trust: str = "none"
    origin: str = ""
    client: str = ""
    client_port: int = 0  # set only where the listener sees the peer itself (direct Tailscale)
    token: str | None = None
    device: Device | None = None
    data: bytes = b""
    json: Any = None
    stream: Iterator[bytes] | None = None
    admitted: bool = False  # past session and CSRF: from here on the request is audited

    @property
    def route(self) -> Route:
        assert self.match.route is not None
        return self.match.route

    @property
    def method(self) -> str:
        return self.scope.method


async def run(
    scope_info: Scope, route: Match, read_body: bodies.BodyReader, app_ctx: AppContext
) -> Response:
    ex = Exchange(
        scope_info,
        route,
        read_body,
        app_ctx,
        Actor("web", role="viewer"),
        dict(scope_info.headers),
    )
    try:
        response = await _stages(ex)
    except Exception as error:
        response = handler.failure(ex, error)
    ratelimit.after(ex, response)
    audit.stage(ex, response)
    headers.stage(ex, response)
    return response


async def _stages(ex: Exchange) -> Response:
    for stage in (listener.stage, host.stage, client.stage, limits.stage):
        if (refused := stage(ex)) is not None:
            return refused
    if ex.match.route is None:
        return _unrouted(ex.match)
    for stage in (session.stage, csrf.stage):
        if (refused := stage(ex)) is not None:
            return refused
    ex.admitted = True
    # The "via" marker of a person's action may sit in the body, so such a body is read early.
    if role.needs_body(ex):
        await _read(ex)
    for stage in (role.stage, ratelimit.stage, stepup.stage):
        if (refused := stage(ex)) is not None:
            return refused
    await _read(ex)
    return await handler.stage(ex)


def _unrouted(match: Match) -> Response:
    if match.status == 405:
        response = Response.error(405, "method not allowed", "method_not_allowed")
        response.headers["allow"] = ", ".join(match.allow)
        return response
    return Response.error(404, "not found", "not_found")


async def _read(ex: Exchange) -> None:
    """Take in the body as the route's policy wants it; once per request."""
    policy = ex.route.policy
    if ex.method in ("GET", "HEAD") or policy.body == "none" or ex.data or ex.stream:
        return
    if ex.method not in limits.NEEDS_LENGTH and ex.headers.get("content-length", "0") == "0":
        return  # a DELETE usually has no body
    if policy.body == "stream":
        ex.stream = ex.body.iterate(asyncio.get_running_loop(), ex.scope.shared.closing)
        return
    ex.data = await ex.body.read()
    if policy.body == "json":
        ex.json = bodies.parse_object(ex.data)
