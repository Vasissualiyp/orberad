"""POST to a push service. The endpoint comes from a browser and is not trusted: it must name a
public host, the connection goes to the address that was checked, and no redirect is followed.
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import os
import re
import socket
import ssl
import threading
import time
from collections.abc import Mapping, Sequence
from urllib.parse import SplitResult, urlsplit

from agentctl_core.kernel import log

LOOPBACK_ENV = "ACTL_PUSH_LOOPBACK"
MAX_ENDPOINT = 1000
MAX_BODY = 4096
MAX_ANSWER = 4096
_PRIVATE_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".lan",
    ".home.arpa",
    ".localdomain",
)
_LABEL = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\Z")
_NUMBER = re.compile(r"(0x[0-9a-f]*|\d+)\Z")
# Config `notify.push_hosts`, set when the program boots; empty allows every public host.
allowed_hosts: tuple[str, ...] = ()


def loopback_allowed(env: Mapping[str, str] | None = None) -> bool:
    """The switch for tests against a fake push service on this machine."""
    return (os.environ if env is None else env).get(LOOPBACK_ENV) == "1"


def log_failure(device: str, error: Exception) -> None:
    # The type only: the message of a transport error may hold the endpoint.
    log.get("push").warning("push to %s failed: %s", device, type(error).__name__)


def check_endpoint(
    url: str, *, allow_loopback: bool = False, hosts: Sequence[str] | None = None
) -> str:
    """The endpoint's host, or ValueError with a short reason."""
    if not isinstance(url, str) or not url or any(not "!" <= c <= "~" for c in url):
        raise ValueError("endpoint is not a URL")
    if len(url) > MAX_ENDPOINT:
        raise ValueError("endpoint is too long")
    if "#" in url or "\\" in url:
        raise ValueError("endpoint may not have a fragment or a backslash")
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        raise ValueError("endpoint is not a URL") from None
    if "@" in parts.netloc:
        raise ValueError("endpoint may not name a user")
    if allow_loopback and parts.scheme == "http" and host in ("127.0.0.1", "::1"):
        return host
    if parts.scheme != "https":
        raise ValueError("endpoint must be https")
    if port not in (None, 443):
        raise ValueError("endpoint port must be 443")
    _check_name(host)
    allowed = allowed_hosts if hosts is None else hosts
    suffixes = [s.lower().lstrip(".") for s in allowed]
    if suffixes and not any(host == s or host.endswith("." + s) for s in suffixes):
        raise ValueError("endpoint host is not allowed")
    return host


def _check_name(host: str) -> None:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("endpoint host must be a name, not an address")
    name = host.removesuffix(".")
    labels = name.split(".")
    # "127.1" and "0x7f.0.0.1" are addresses to the resolver.
    if not all(_LABEL.match(part) for part in labels) or _NUMBER.match(labels[-1]):
        raise ValueError("endpoint host must be a name")
    if len(labels) < 2 or ("." + name).endswith(_PRIVATE_SUFFIXES):
        raise ValueError("endpoint host is not public")


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _public(address: str) -> bool:
    """Public, and so is any IPv4 address the IPv6 one carries (mapped, 6to4, Teredo, NAT64)."""
    ip = ipaddress.ip_address(address.partition("%")[0])
    found: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            found = [ip.ipv4_mapped]
        found += [x for x in (ip.sixtofour, ip.teredo and ip.teredo[1]) if x]
        if ip in _NAT64:
            found.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return all(x.is_global and not x.is_multicast for x in found)


def post(
    url: str,
    body: bytes,
    headers: Mapping[str, str],
    *,
    allow_loopback: bool = False,
    connect_s: float = 5.0,
    total_s: float = 10.0,
) -> int | None:
    """The status of the answer, or None on any failure to get one."""
    deadline = time.monotonic() + total_s
    try:
        host = check_endpoint(url, allow_loopback=allow_loopback)
        if len(body) > MAX_BODY:
            return None
        parts = urlsplit(url)
        secure = parts.scheme == "https"
        port = parts.port or (443 if secure else 80)
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses = [info[4] for info in found]
        # One private address among them refuses all: the name is not to be trusted.
        if secure and not all(_public(a[0]) for a in addresses):
            return None
        sock = _connect(addresses, connect_s, deadline)
        return _exchange(sock, parts, body, headers, deadline)
    except (OSError, ValueError, http.client.HTTPException):
        return None


def _connect(addresses: list, connect_s: float, deadline: float) -> socket.socket:
    """A connection to the first of the checked addresses that answers."""
    failure: OSError = TimeoutError("no address")
    for address in addresses:
        left = min(connect_s, deadline - time.monotonic())
        if left <= 0:
            break
        try:
            return socket.create_connection(address[:2], timeout=left)
        except OSError as error:
            failure = error
    raise failure


def _exchange(
    sock: socket.socket,
    parts: SplitResult,
    body: bytes,
    headers: Mapping[str, str],
    deadline: float,
) -> int:
    host, port = (parts.hostname or "").lower(), parts.port
    # A second handle, to cut a server off that sends its answer a byte at a time.
    raw = sock.dup()

    def cut() -> None:
        with contextlib.suppress(OSError):
            raw.shutdown(socket.SHUT_RDWR)

    left = max(deadline - time.monotonic(), 0.001)
    timer = threading.Timer(left, cut)
    timer.daemon = True
    timer.start()
    connection = None
    try:
        sock.settimeout(left)
        if parts.scheme == "https":
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=host.removesuffix("."))
            connection = http.client.HTTPSConnection(host, port, timeout=left)
        else:
            connection = http.client.HTTPConnection(host, port, timeout=left)
        connection.sock = sock
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        connection.request("POST", path, body, dict(headers))
        response = connection.getresponse()
        status = response.status
        with contextlib.suppress(OSError, http.client.HTTPException):
            response.read(MAX_ANSWER)
        return status
    finally:
        timer.cancel()
        if connection is not None:
            connection.close()
        sock.close()
        raw.close()
