"""Binding the sockets and running uvicorn on them, with limits on the request head."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import grp
import ipaddress
import json
import os
import socket
import stat
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from agentctl_core.auth import exposure, runtime
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import ActlError
from agentctl_core.web.pipeline.run import Listener, ProxyProof

BACKLOG = 2048
MAX_HEAD = 16 * 1024


class ListenRefused(ActlError):
    """An address this server will not listen on."""

    code = "config"


class ListenFailed(ActlError):
    """An address that could not be bound."""

    code = "listen"


def _refused(spec: exposure.ListenSpec, why: str) -> ListenRefused:
    return ListenRefused(f"refusing to listen on {spec.address}: {why}")


def parse(address: str, *, trust: str = "none", tag: str = "") -> Listener:
    """One address as a pipeline listener; port 0 (any free one) is allowed here."""
    any_port = not address.startswith("unix:") and address.endswith(":0")
    entry = {"address": address[:-1] + "1" if any_port else address, "trust": trust}
    try:
        spec = exposure.parse_listen(entry, own_uid=os.getuid())
    except exposure.ExposureError as error:
        raise ListenRefused(f"refusing to listen on {address}: {error}") from None
    found = dataclasses.replace(_listener(spec), tag=tag or address)
    return dataclasses.replace(found, port=0) if any_port else found


def _listener(spec: exposure.ListenSpec) -> Listener:
    """The pipeline's view of a spec; reads the proxy's secret."""
    proxy = None
    if spec.trust == "proxy":
        secret, peers = b"", ()
        if spec.kind == "tcp":
            try:
                secret = runtime.read_secret(spec.proxy_secret_file)
            except ValueError as error:
                why = f"proxy_secret_file {spec.proxy_secret_file}: {error}"
                raise _refused(spec, why) from None
            peers = tuple(ipaddress.ip_network(p, strict=False) for p in spec.proxy_peers)
        proxy = ProxyProof(secret, peers, spec.proxy_hops, spec.identity_headers)
    return Listener(
        spec.address,
        spec.trust,
        spec.host,
        spec.port,
        unix=spec.path,
        tls=bool(spec.tls_cert),
        peers=spec.peers if spec.trust == "tailscale" else (),
        proxy=proxy,
    )


def from_config(config: Config, port: int | None = None) -> list[Listener]:
    """The configured listeners. `port` (else web.port) replaces the first TCP port."""
    try:
        plan = exposure.classify(config, port=port, own_uid=os.getuid())
    except exposure.ExposureError as error:
        raise ListenRefused(str(error)) from None
    return [_listener(spec) for spec in plan.listeners]


@dataclass
class Bound:
    """A listening socket and what it is called."""

    listener: Listener  # with the real port
    sock: socket.socket
    tls: tuple[str, str] | None = None  # (certificate, key)

    @property
    def url(self) -> str:
        item = self.listener
        if item.unix:
            return f"unix:{item.unix}"
        host = f"[{item.host}]" if ":" in item.host else item.host
        return f"{'https' if item.tls else 'http'}://{host}:{item.port}/"

    def close(self) -> None:
        self.sock.close()
        if self.listener.unix:
            with contextlib.suppress(OSError):
                os.unlink(self.listener.unix)


def open_listeners(plan: exposure.Plan) -> list[Bound]:
    """Every listener of a checked plan, bound. Each file is read and checked before the first
    socket is made; a failure leaves nothing open."""
    if problems := runtime.file_problems(plan):
        raise ListenRefused(f"refusing to listen on {problems[0].text}")
    prepared = [(spec, _listener(spec)) for spec in plan.listeners]
    bound: list[Bound] = []
    try:
        for spec, listener in prepared:
            tls = (spec.tls_cert, spec.tls_key) if spec.tls_cert else None
            bound.append(bind(listener, group=spec.group, tls=tls))
    except BaseException:
        for item in bound:
            item.close()
        raise
    return bound


def bind(listener: Listener, *, group: str = "", tls: tuple[str, str] | None = None) -> Bound:
    where = f"unix:{listener.unix}" if listener.unix else f"{listener.host}:{listener.port}"
    try:
        bound = _bind_unix(listener, group) if listener.unix else _bind_tcp(listener)
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            reason = "address already in use" + ("" if listener.unix else " (use --port)")
        else:
            reason = error.strerror or str(error)
        raise ListenFailed(f"cannot listen on {where}: {reason}") from None
    bound.tls = tls
    return bound


def _bind_tcp(listener: Listener) -> Bound:
    # "localhost" is bound as a number, so that nothing can make the name point elsewhere.
    host = "127.0.0.1" if listener.host == "localhost" else listener.host
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    # Only numbers reach this; it turns a zone ("%eth0") into the scope of the address.
    found = socket.getaddrinfo(
        host, listener.port, family, socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST
    )
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6 and ipaddress.ip_address(host).is_unspecified:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind(found[0][4])
        sock.listen(BACKLOG)
    except OSError:
        sock.close()
        raise
    port = sock.getsockname()[1]
    return Bound(dataclasses.replace(listener, port=port), sock)


def _bind_unix(listener: Listener, group: str) -> Bound:
    _clear_stale(listener.unix)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    made = False
    try:
        sock.bind(listener.unix)
        made = True
        # Both before listen: nobody can connect in between.
        if group:
            os.chown(listener.unix, -1, grp.getgrnam(group).gr_gid)
        os.chmod(listener.unix, 0o660 if group else 0o600)
        sock.listen(BACKLOG)
    except (OSError, KeyError) as error:
        sock.close()
        if made:
            with contextlib.suppress(OSError):
                os.unlink(listener.unix)
        if isinstance(error, KeyError):
            raise ListenRefused(f"there is no group {group!r}") from None
        raise
    return Bound(listener, sock)


def _clear_stale(path: str) -> None:
    """Remove a socket nobody listens on; leave everything else to make bind fail."""
    try:
        if not stat.S_ISSOCK(os.lstat(path).st_mode):
            return
    except FileNotFoundError:
        return
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        try:
            probe.connect(path)
        except ConnectionRefusedError:
            os.unlink(path)


# Headers of the answers that uvicorn gives by itself, before any request reaches the pipeline.
_STATIC = (
    ("content-type", "application/json"),
    ("content-security-policy", "default-src 'none'"),
    ("cross-origin-opener-policy", "same-origin"),
    ("cache-control", "no-store"),
    ("connection", "close"),
)
SERVER_HEADERS = [("x-content-type-options", "nosniff"), ("referrer-policy", "no-referrer")]


class GuardedH11(H11Protocol):
    """uvicorn's HTTP/1.1 protocol with a time limit for the request head, its own error
    answers (also the one for too many requests at once) carrying the security headers, and the
    peer of a unix socket in the scope.

    The limit runs from the start of the connection, and again from the end of every answer,
    until the next request head is complete.
    """

    header_timeout = 10.0
    _guard: Any = None
    peer: dict[str, int] | None = None  # who is at the other end of a unix socket
    limit: int | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # uvicorn would answer in plain text with no security headers: the limit is applied here.
        self.limit, self.limit_concurrency = self.limit_concurrency, None

    def connection_made(self, transport: Any) -> None:
        super().connection_made(transport)
        self.peer = peer_credentials(transport.get_extra_info("socket"))
        self._arm()

    def connection_lost(self, exc: Exception | None) -> None:
        self._disarm()
        super().connection_lost(exc)

    def handle_events(self) -> None:
        before, app = self.cycle, self.app
        if self.limit is not None and max(len(self.connections), len(self.tasks)) >= self.limit:
            self.app = unavailable  # used only if a request starts in this call
        try:
            super().handle_events()
        finally:
            self.app = app
        if self.cycle is not before:  # a request head is complete
            self._disarm()
            if self.peer is not None:
                # The application has not run yet: it starts on a later turn of the loop.
                self.cycle.scope["actl.peer"] = self.peer

    def on_response_complete(self) -> None:
        before = self.cycle
        super().on_response_complete()  # may already start a pipelined request
        if self.cycle is before and not self.transport.is_closing():
            self._arm()

    def _arm(self) -> None:
        self._disarm()
        self._guard = self.loop.call_later(self.header_timeout, self._expired)

    def _disarm(self) -> None:
        if self._guard is not None:
            self._guard.cancel()
            self._guard = None

    def _expired(self) -> None:
        if not self.transport.is_closing():
            self.transport.close()

    def send_400_response(self, msg: str) -> None:
        # Nothing can be said once the answer to the current request has begun.
        cycle = self.cycle
        if cycle is None or cycle.response_complete or not cycle.response_started:
            too_large = len(self.conn.trailing_data[0]) > MAX_HEAD
            self.transport.write(refusal(431 if too_large else 400))
        self.transport.close()


async def unavailable(scope: Any, receive: Any, send: Any) -> None:
    """The answer to a request beyond `limit_concurrency`; uvicorn adds SERVER_HEADERS."""
    body = json.dumps({"error": "the server is busy", "code": "busy"}).encode()
    headers = [(name.encode(), value.encode()) for name, value in _STATIC]
    headers.append((b"content-length", str(len(body)).encode()))
    await send({"type": "http.response.start", "status": 503, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def peer_credentials(sock: Any) -> dict[str, int] | None:
    """{"pid", "uid", "gid"} of the process at the other end, as the kernel says (Linux); None
    for anything but a unix socket."""
    if sock is None or sock.family != socket.AF_UNIX or not hasattr(socket, "SO_PEERCRED"):
        return None
    try:
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except OSError:
        return None
    return dict(zip(("pid", "uid", "gid"), struct.unpack("3i", raw), strict=True))


def refusal(status: int) -> bytes:
    """A whole answer, as bytes, for a request that could not be read."""
    code, text = (
        ("headers_too_large", "the request headers are too large")
        if status == 431
        else ("bad_request", "invalid request")
    )
    body = json.dumps({"error": text, "code": code}).encode()
    lines = [f"HTTP/1.1 {status} {HTTPStatus(status).phrase}"]
    lines += [f"{name}: {value}" for name, value in (*_STATIC, *SERVER_HEADERS)]
    lines.append(f"content-length: {len(body)}")
    return "\r\n".join(lines).encode() + b"\r\n\r\n" + body


class Server(uvicorn.Server):
    """A uvicorn server that leaves the signals to the program."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def server(app: Any, *, header_timeout: float, tls: tuple[str, str] | None = None) -> Server:
    certificate, key = tls or (None, None)
    protocol = type("Protocol", (GuardedH11,), {"header_timeout": header_timeout})
    return Server(
        uvicorn.Config(
            app,
            http=protocol,
            ws="none",
            interface="asgi3",
            lifespan="off",
            server_header=False,
            date_header=True,
            access_log=False,
            proxy_headers=False,
            timeout_keep_alive=5,
            timeout_graceful_shutdown=2,
            limit_concurrency=256,
            h11_max_incomplete_event_size=MAX_HEAD,
            headers=SERVER_HEADERS,
            log_config=None,
            ssl_certfile=certificate,
            ssl_keyfile=key,
        )
    )
