"""Every way to claim to be somebody, against every kind of listener, over real sockets."""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import ipaddress
import json
import os
import socket
import tempfile
import time
from collections.abc import Iterator

import pytest

from agentctl_core.auth import exposure
from agentctl_core.auth.exposure import TAILNET_V4
from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.testing.web import InProcessServer, exchange
from agentctl_core.web import listeners, serve
from agentctl_core.web.pipeline import client, host, listener, run

PUBLIC = "https://agents.example.com"
SECRET = "s3cret-" * 6
PEER = str(TAILNET_V4[7])
UID = os.getuid()
PROXY = run.ProxyProof(identity_headers=("remote-user",))
TCP_PROXY = dataclasses.replace(
    PROXY, secret=SECRET.encode(), peers=(ipaddress.ip_network("127.0.0.0/8"),)
)
# tag -> (trust, on a unix socket, peers, proxy)
KINDS = {
    "tcp": ("none", False, (), None),
    "unix": ("none", True, (), None),
    "tailscale": ("tailscale", True, (0,), None),
    "unix-proxy": ("proxy", True, (), PROXY),
    "tcp-proxy": ("proxy", False, (), TCP_PROXY),
}
UNPROVEN = ("tcp", "unix", "tailscale")
PROXIES = ("unix-proxy", "tcp-proxy")
NAMES = sorted(
    {
        *exposure.IDENTITY_NAMES,
        *(prefix + "user" for prefix in exposure.IDENTITY_PREFIXES),
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "tailscale-user-login",
        "tailscale-user-name",
        "tailscale-headers-info",
        "cf-access-jwt-assertion",
        "x-authentik-username",
    }
    - {"remote-user"}
)
SPOOFS = [*NAMES, *(n.replace("-", "_") for n in NAMES if "-" in n)]


def _echo(req):
    return {
        "headers": dict(req.headers),
        "client": req.client,
        "trust": req.trust,
        "origin": req.origin,
    }


class _Probe:
    id = "probe.routes"
    owner = "probe"

    def register(self, api):
        public = Policy(role="public", body="none")
        api.points.contribute("core.routes", Route("GET", "/api/x/probe/echo", _echo, public))


class World:
    """One server with one listener of every kind."""

    def __init__(self, server: InProcessServer, directory: str, kinds=KINDS) -> None:
        self.server, self.addresses, bound = server, {}, []
        for tag, (trust, unix, peers, proxy) in kinds.items():
            sock = socket.socket(socket.AF_UNIX if unix else socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(f"{directory}/{tag}.sock" if unix else ("127.0.0.1", 0))
            sock.listen()
            path = sock.getsockname() if unix else ""
            where, port = ("", 0) if unix else sock.getsockname()
            made = run.Listener(tag, trust, where, port, unix=path, peers=peers, proxy=proxy)
            bound.append(listeners.Bound(made, sock))
            self.addresses[tag] = path or (where, port)
        self.running = serve.Running(server.context, bound)
        asyncio.run_coroutine_threadsafe(self.running.start(), server._loop).result(10)

    def close(self) -> None:
        asyncio.run_coroutine_threadsafe(self.running.stop(), self.server._loop).result(10)

    def send(self, tag: str, headers: list[tuple[str, str]], *, host: str = "") -> tuple[int, dict]:
        """(status, body) of a GET of the probe; `headers` are sent exactly, repeats included."""
        address = self.addresses[tag]
        unix = isinstance(address, str)
        usual = "agents.example.com" if tag in PROXIES else "localhost"
        host = host or (usual if unix or tag in PROXIES else f"127.0.0.1:{address[1]}")
        lines = [f"Host: {host}", "Connection: close", *(f"{n}: {v}" for n, v in headers)]
        head = "\r\n".join(["GET /api/x/probe/echo HTTP/1.1", *lines]) + "\r\n\r\n"
        with socket.socket(socket.AF_UNIX if unix else socket.AF_INET) as sock:
            sock.settimeout(10)
            sock.connect(address)
            sock.sendall(head.encode("latin-1"))
            received = b""
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and (part := sock.recv(65536)):
                received += part
        status = int(received.split(b" ", 2)[1])
        return status, json.loads(received.partition(b"\r\n\r\n")[2])


@pytest.fixture
def world() -> Iterator[World]:
    with (
        tempfile.TemporaryDirectory() as directory,  # short: a socket path has a limit
        InProcessServer([_Probe()], settings={"web": {"public_url": PUBLIC}}) as server,
    ):
        made = World(server, directory)
        try:
            yield made
        finally:
            made.close()


def _proof(tag: str) -> list[tuple[str, str]]:
    """What the proxy itself sends."""
    if tag not in PROXIES:
        return []
    chain = [("X-Forwarded-For", "192.0.2.1, 198.51.100.9")]
    return chain if tag == "unix-proxy" else [*chain, ("X-Actl-Proxy-Secret", SECRET)]


def _claims(headers: dict) -> dict:
    return {k: v for k, v in headers.items() if client.claims_identity(k)}


@pytest.mark.parametrize("tag", UNPROVEN)
def test_without_a_proof_every_claim_is_dropped(world: World, tag: str) -> None:
    forged = [(name, PEER) for name in SPOOFS if name.replace("_", "-") == name]
    underscored = [(name, PEER) for name in SPOOFS if "_" in name]
    for sent in (forged, underscored, [("Remote-User", "mallory"), ("Forwarded", "for=x")]):
        status, seen = world.send(tag, [*sent, ("X-Actl-Proxy-Secret", SECRET), ("Accept", "a")])
        assert status == 200, seen
        assert _claims(seen["headers"]) == {}
        assert "x-actl-proxy-secret" not in seen["headers"]
        assert seen["headers"]["accept"] == "a"
        assert seen["trust"] == "none"
        assert seen["client"] == ("127.0.0.1" if tag == "tcp" else "unix")
        assert seen["origin"].startswith("http://")


@pytest.mark.parametrize("tag", PROXIES)
def test_a_proven_proxy_passes_on_only_what_is_listed(world: World, tag: str) -> None:
    others = [n for n in SPOOFS if n not in ("x-forwarded-for", "x_forwarded_for")]
    dashed = [(n, "203.0.113.1") for n in others if "_" not in n]
    underscored = [(n, "203.0.113.1") for n in others if "_" in n]
    for forged in (dashed, underscored):  # both at once would be a repeat
        status, seen = world.send(tag, [*_proof(tag), *forged, ("Remote-User", "alice")])
        assert status == 200, seen
        assert _claims(seen["headers"]) == {"remote-user": "alice"}
        assert "x-actl-proxy-secret" not in seen["headers"]
        assert (seen["client"], seen["trust"], seen["origin"]) == ("198.51.100.9", "proxy", PUBLIC)


@pytest.mark.parametrize("tag", KINDS)
@pytest.mark.parametrize(
    "name",
    ["Tailscale-User-Login", "X-Forwarded-For", "Cf-Access-Jwt-Assertion", "Forwarded",
     "X-Real-IP", "Remote-User", "X-Actl-Proxy-Secret"],
)  # fmt: skip
def test_a_repeated_header_is_400(world: World, tag: str, name: str) -> None:
    for other in (name, name.replace("-", "_"), name.lower()):
        sent = [(name, PEER), (other, PEER)]
        if name.count("-") == 0 and other == name.replace("-", "_"):
            continue
        status, body = world.send(tag, sent)
        assert (status, body["code"]) == (400, "bad_request"), (name, other)


@pytest.mark.parametrize("tag", KINDS)
def test_a_funnel_request_is_refused_on_every_listener(world: World, tag: str) -> None:
    for name in ("Tailscale-Funnel-Request", "Tailscale_Funnel_Request"):
        status, body = world.send(tag, [*_proof(tag), (name, "?1")])
        assert (status, body["code"]) == (403, "funnel")


def test_the_tcp_proxy_without_the_secret_is_untrusted(world: World) -> None:
    chain = [("X-Forwarded-For", "198.51.100.9"), ("Remote-User", "alice")]
    for extra in ([], [("X-Actl-Proxy-Secret", SECRET[:-1] + "x")]):
        status, body = world.send("tcp-proxy", [*chain, *extra])
        assert (status, body["code"]) == (403, "untrusted")
    status, body = world.send("tcp-proxy", [*chain, *[("X-Actl-Proxy-Secret", SECRET)] * 2])
    assert (status, body["code"]) == (400, "bad_request")


@pytest.mark.parametrize("tag", PROXIES)
def test_a_proxy_that_sends_junk_for_the_client_is_400(world: World, tag: str) -> None:
    sent = [*_proof(tag)[1:], ("X-Forwarded-For", "192.0.2.1, junk")]
    assert world.send(tag, sent)[0] == 400


def test_own_uid_on_tailscale_socket(world: World) -> None:
    """Every agent runs as the owner: what it writes into the socket counts for nothing."""
    sent = [
        ("Tailscale-User-Login", "alice@example.com"),
        ("X-Forwarded-For", PEER),
        ("X-Forwarded-Host", "agents.example.com"),
        ("X-Forwarded-Proto", "https"),
    ]
    status, seen = world.send("tailscale", sent)
    assert status == 200
    assert (seen["trust"], seen["client"], seen["origin"]) == ("none", "unix", "http://localhost")
    assert _claims(seen["headers"]) == {}


def test_a_peer_listed_for_the_socket_is_believed() -> None:
    """With SO_PEERCRED read from the real socket; only a configuration refuses the own uid."""
    if "actl.peer" not in inspect.getsource(listeners):
        pytest.skip("the listeners of this tree do not read the peer of a unix socket")
    kinds = {"tailscale": ("tailscale", True, (UID,), None)}
    sent = [
        ("Tailscale-User-Login", "alice@example.com"),
        ("X-Forwarded-For", PEER),
        ("X-Forwarded-Host", "agents.example.com"),
        ("X-Forwarded-Proto", "https"),
    ]
    with (
        tempfile.TemporaryDirectory() as directory,
        InProcessServer([_Probe()], settings={"web": {"public_url": PUBLIC}}) as server,
    ):
        made = World(server, directory, kinds)
        try:
            status, seen = made.send("tailscale", sent)
        finally:
            made.close()
    assert status == 200, seen
    assert (seen["trust"], seen["client"], seen["origin"]) == ("tailscale", PEER, PUBLIC)
    assert _claims(seen["headers"]) == {"tailscale-user-login": "alice@example.com"}


@pytest.mark.parametrize("tag", KINDS)
def test_the_stages_with_a_proven_peer_keep_only_that_listeners_headers(tag: str) -> None:
    trust, unix, peers, proxy = KINDS[tag]
    where = run.Listener(
        tag, trust, "" if unix else "127.0.0.1", 0 if unix else 8790,
        unix="/tmp/x.sock" if unix else "", peers=(UID,) if peers else (), proxy=proxy,
    )  # fmt: skip
    sent = {name: "forged" for name in SPOOFS}
    sent |= {"host": "agents.example.com", "x-forwarded-for": PEER, "remote-user": "alice"}
    sent |= {"x-forwarded-host": "agents.example.com", "x-forwarded-proto": "https"}
    sent |= {"x-actl-proxy-secret": SECRET}
    del sent["x_forwarded_for"]
    if tag == "tcp":
        sent["host"] = "127.0.0.1:8790"
    if tag in ("unix", "tailscale"):
        sent["host"] = "localhost"
    ex = exchange(headers=sent, listener=where, peer_uid=UID)
    ex.app.public_url = PUBLIC
    for stage in (listener.stage, host.stage, client.stage):
        assert stage(ex) is None
    kept = {
        "tailscale": {"tailscale-user-login", "tailscale-user-name"},
        "unix-proxy": {"remote-user"},
        "tcp-proxy": {"remote-user"},
    }.get(tag, set())
    assert set(_claims(ex.headers)) == kept
