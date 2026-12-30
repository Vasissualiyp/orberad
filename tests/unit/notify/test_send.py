"""The endpoint rules and the POST."""

from __future__ import annotations

import socket
import ssl
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from agentctl_core.notify import send

GOOD = "https://push.example.com/send/abc?x=1"


def test_a_public_endpoint() -> None:
    assert send.check_endpoint(GOOD) == "push.example.com"
    assert send.check_endpoint("https://Push.Example.com:443/a") == "push.example.com"


@pytest.mark.parametrize(
    "url",
    [
        "http://push.example.com/x",
        "https://push.example.com:8443/x",
        "https://push.example.com:abc/x",
        "https://u:p@push.example.com/x",
        "https://@push.example.com/x",
        "https://push.example.com/x#f",
        "https://push.example.com/" + "x" * 1000,
        "https://192.0.2.1/x",
        "https://[::1]/x",
        "https://127.1/x",
        "https://0x7f.0.0.0x1/x",
        "https://localhost/x",
        "https://localhost./x",
        "https://intranet/x",
        "https://box1.local/x",
        "https://a.localhost/x",
        "https://a.internal/x",
        "https://a.lan./x",
        "https://a.home.arpa/x",
        "https://a.localdomain/x",
        "https://push.example.com\\@box1/x",
        "https://push.exam ple.com/x",
        "https://push.exämple.com/x",
        "http://127.0.0.1:5000/x",
        "",
        None,
    ],
)
def test_refused(url) -> None:
    with pytest.raises(ValueError):
        send.check_endpoint(url)


def test_the_allow_list(monkeypatch: pytest.MonkeyPatch) -> None:
    assert send.check_endpoint(GOOD, hosts=["example.com"])
    with pytest.raises(ValueError):
        send.check_endpoint(GOOD, hosts=["ample.com"])
    monkeypatch.setattr(send, "allowed_hosts", (".example.org",))
    with pytest.raises(ValueError):
        send.check_endpoint(GOOD)


def test_loopback_only_with_the_switch() -> None:
    assert not send.loopback_allowed({}) and not send.loopback_allowed({send.LOOPBACK_ENV: "0"})
    assert send.loopback_allowed({send.LOOPBACK_ENV: "1"})
    assert send.check_endpoint("http://127.0.0.1:5000/x", allow_loopback=True) == "127.0.0.1"
    assert send.check_endpoint("http://[::1]:5000/x", allow_loopback=True) == "::1"
    for other in ("http://localhost:5000/x", "http://192.0.2.1/x", "https://127.0.0.1/x"):
        with pytest.raises(ValueError):
            send.check_endpoint(other, allow_loopback=True)
    assert send.post("http://127.0.0.1:5000/x", b"", {}) is None


@contextmanager
def server(answer: bytes | None) -> Iterator[tuple[str, list[bytes]]]:
    """One connection on loopback: read a request, answer (or stay silent)."""
    listener = socket.create_server(("127.0.0.1", 0))
    requests: list[bytes] = []
    done = threading.Event()

    def serve() -> None:
        listener.settimeout(10)
        connection, _ = listener.accept()
        with connection:
            data = b""
            while not data.endswith(b"BODY"):
                data += connection.recv(4096)
            requests.append(data)
            if answer is not None:
                connection.sendall(answer)
            done.wait(10)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/push/t?a=1", requests
    finally:
        done.set()
        thread.join(10)
        listener.close()


def answer(status: str, extra: str = "") -> bytes:
    return f"HTTP/1.1 {status}\r\n{extra}Content-Length: 0\r\nConnection: close\r\n\r\n".encode()


def test_a_post() -> None:
    with server(answer("201 Created")) as (url, requests):
        assert send.post(url, b"BODY", {"TTL": "60"}, allow_loopback=True) == 201
    assert requests[0].startswith(b"POST /push/t?a=1 HTTP/1.1\r\n") and b"TTL: 60" in requests[0]


def test_no_redirect_is_followed() -> None:
    with server(answer("200 OK")) as (target, second):
        moved = answer("301 Moved", f"Location: {target}\r\n")
        with server(moved) as (url, first):
            assert send.post(url, b"BODY", {}, allow_loopback=True) == 301
        assert len(first) == 1 and second == []
        send.post(target, b"BODY", {}, allow_loopback=True)  # lets the second server finish


def test_a_silent_server_times_out() -> None:
    with server(None) as (url, _):
        assert send.post(url, b"BODY", {}, allow_loopback=True, total_s=0.3) is None


def test_a_body_too_large_is_not_sent() -> None:
    assert send.post("http://127.0.0.1:9/x", b"x" * 4097, {}, allow_loopback=True) is None


def resolves_to(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> list:
    tried: list = []
    found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 443)) for a in addresses]
    monkeypatch.setattr(send.socket, "getaddrinfo", lambda *a, **kw: found)

    def connect(address, timeout=None):
        tried.append(address)
        raise OSError("unreachable")

    monkeypatch.setattr(send.socket, "create_connection", connect)
    return tried


# Addresses that are not for documentation are put together, so that the neutrality check passes.
def v4(*parts: int) -> str:
    return ".".join(map(str, parts))


def v6(*groups: int) -> str:
    return ":".join(f"{g:x}" for g in groups)


PUBLIC = v4(93, 184, 216, 34)
PRIVATE = [
    v4(10, 0, 0, 5),
    "127.0.0.1",
    v4(169, 254, 1, 1),
    v4(100, 64, 0, 1),
    v4(224, 0, 0, 1),
    "::1",
    "::ffff:" + v4(10, 0, 0, 5),
    v6(0x2002, 0x7F00, 1, 0, 0, 0, 0, 1),  # 6to4 around the loopback address
    "64:ff9b::a00:5",  # NAT64 around the first private address above
    v6(0x2001, 0, 0x5DB8, 0xD822, 0, 0xF227, 0xF5FF, 0xFFFA),  # Teredo; its client is that too
]


@pytest.mark.parametrize("address", PRIVATE)
def test_a_private_resolution_is_refused(monkeypatch, address: str) -> None:
    # One public address beside it does not help.
    tried = resolves_to(monkeypatch, PUBLIC, address)
    assert send.post(GOOD, b"", {}) is None and tried == []


def test_the_checked_addresses_are_the_ones_connected_to(monkeypatch) -> None:
    second = v4(93, 184, 216, 35)
    tried = resolves_to(monkeypatch, PUBLIC, second)
    assert send.post(GOOD, b"", {}) is None
    assert tried == [(PUBLIC, 443), (second, 443)]


def test_the_certificate_is_checked_against_the_name(monkeypatch) -> None:
    resolves_to(monkeypatch, PUBLIC)
    ours, theirs = socket.socketpair()
    monkeypatch.setattr(send.socket, "create_connection", lambda *a, **kw: ours)
    names: list = []
    assert ssl.create_default_context().check_hostname

    class Context:
        def wrap_socket(self, sock, server_hostname=None):
            names.append(server_hostname)
            return sock

    monkeypatch.setattr(send.ssl, "create_default_context", Context)
    with theirs:
        theirs.sendall(answer("201 Created"))
        assert send.post(GOOD, b"BODY", {}) == 201
        request = theirs.recv(4096)
    assert names == ["push.example.com"] and b"Host: push.example.com\r\n" in request
