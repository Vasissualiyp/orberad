import asyncio
import dataclasses
import datetime
import errno
import grp
import json
import os
import socket
import ssl
import stat
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from uvicorn.protocols.http.h11_impl import H11Protocol

from agentctl_core.auth import exposure
from agentctl_core.kernel.config import Config
from agentctl_core.web import listeners


@pytest.mark.parametrize(
    ("address", "host", "port"),
    [
        ("127.0.0.1:8790", "127.0.0.1", 8790),
        ("localhost:0", "localhost", 0),
        ("[::1]:9", "::1", 9),
    ],
)
def test_loopback_addresses(address: str, host: str, port: int) -> None:
    found = listeners.parse(address)
    assert (found.host, found.port, found.trust) == (host, port, "none")


@pytest.mark.parametrize(
    "address",
    [
        "example.com:8790",
        ":8790",
        "127.0.0.1",
        "127.0.0.1:70000",
        "unix:relative",
        "unix:/" + "a" * 120,
    ],
)
def test_other_addresses_are_refused(address: str) -> None:
    with pytest.raises(listeners.ListenRefused, match="refusing to listen on"):
        listeners.parse(address)


def test_an_unknown_trust_is_refused() -> None:
    with pytest.raises(listeners.ListenRefused, match="not known"):
        listeners.parse("127.0.0.1:8790", trust="cloud")


def _config(**web) -> Config:
    return Config({"web": web})


def test_the_port_replaces_the_first_tcp_port() -> None:
    entries = [{"address": "unix:/tmp/a"}, {"address": "127.0.0.1:1"}, {"address": "[::1]:2"}]
    found = listeners.from_config(_config(listen=entries), 0)
    assert [item.port for item in found] == [0, 0, 2]
    assert listeners.from_config(_config(port=7))[0].port == 7
    assert listeners.from_config(_config(port=7), 8)[0].port == 8
    assert listeners.from_config(Config())[0].port == 8790


@pytest.mark.parametrize("web", [{"listen": []}, {"port": "80"}, {"port": True}])
def test_bad_settings_are_refused(web: dict) -> None:
    with pytest.raises(listeners.ListenRefused):
        listeners.from_config(_config(**web))


def test_a_port_in_use() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        with pytest.raises(listeners.ListenFailed) as caught:
            listeners.bind(listeners.parse(f"127.0.0.1:{port}"))
    assert str(caught.value) == (
        f"cannot listen on 127.0.0.1:{port}: address already in use (use --port)"
    )


def test_bind_reports_the_real_port() -> None:
    bound = listeners.bind(listeners.parse("localhost:0"))
    try:
        assert bound.listener.port and bound.url == f"http://localhost:{bound.listener.port}/"
        assert bound.sock.getsockname()[0] == "127.0.0.1"
    finally:
        bound.close()


def test_a_unix_socket_is_private_and_a_stale_one_is_replaced(tmp_path) -> None:
    short = f"/tmp/actl-test-{os.getuid()}-{os.getpid()}.sock"
    old = socket.socket(socket.AF_UNIX)
    old.bind(short)
    old.close()
    bound = listeners.bind(listeners.parse(f"unix:{short}"))
    try:
        assert stat.S_IMODE(os.stat(short).st_mode) == 0o600
        with pytest.raises(listeners.ListenFailed, match="in use"):
            listeners.bind(listeners.parse(f"unix:{short}"))
    finally:
        bound.close()
    assert not os.path.exists(short)


def test_a_file_in_the_way_is_left_alone(tmp_path) -> None:
    short = f"/tmp/actl-test-{os.getuid()}-{os.getpid()}.file"
    with open(short, "w") as handle:
        handle.write("keep")
    try:
        with pytest.raises(listeners.ListenFailed):
            listeners.bind(listeners.parse(f"unix:{short}"))
        with open(short) as handle:
            assert handle.read() == "keep"
    finally:
        os.unlink(short)


def _plan(*listen: dict, **web) -> exposure.Plan:
    settings = Config({"web": {"listen": list(listen), **web}})
    return exposure.classify(settings, own_uid=os.getuid())


@pytest.fixture
def short() -> Iterator[Path]:
    """A directory with a path short enough for a unix socket."""
    with tempfile.TemporaryDirectory(prefix="actl-l-") as found:
        yield Path(found)


def test_the_trust_reaches_the_pipeline_listener(short: Path) -> None:
    secret = short / "secret"
    secret.write_text("s" * 40 + "\n")
    secret.chmod(0o600)
    proxy_entry = {
        "address": "127.0.0.1:1",
        "trust": "proxy",
        "proxy_secret_file": str(secret),
        "proxy_peers": ["127.0.0.1", "192.0.2.0/24"],
        "proxy_hops": 2,
        "identity_headers": ["X-User"],
    }
    entries = [
        proxy_entry,
        {"address": f"unix:{short}/p", "trust": "proxy"},
        {"address": f"unix:{short}/t", "trust": "tailscale", "peers": [0, 7]},
        {"address": "127.0.0.1:2", "tls_cert": "/c", "tls_key": "/k"},
    ]
    tcp, unix, tail, tls = listeners.from_config(_config(listen=entries, public_url="https://a.b"))
    assert tcp.proxy.secret == b"s" * 40 and tcp.proxy.hops == 2
    assert tcp.proxy.identity_headers == ("x-user",)
    assert [str(n) for n in tcp.proxy.peers] == ["127.0.0.1/32", "192.0.2.0/24"]
    assert "s" * 40 not in repr(tcp)
    assert (unix.proxy.secret, unix.proxy.peers, unix.peers) == (b"", (), ())
    assert tail.peers == (0, 7) and tail.proxy is None
    assert tls.tls and not tcp.tls and tls.peers == ()


@pytest.mark.parametrize(
    ("content", "mode", "why"),
    [("short", 0o600, "less than 32"), ("s" * 40, 0o644, "0600"), (None, 0o600, "No such")],
)
def test_a_bad_proxy_secret_stops_before_any_bind(short: Path, content, mode, why) -> None:
    secret = short / "secret"
    if content is not None:
        secret.write_text(content)
        secret.chmod(mode)
    first = {"address": f"unix:{short}/first"}
    entry = {
        "address": "127.0.0.1:1",
        "trust": "proxy",
        "proxy_secret_file": str(secret),
        "proxy_peers": ["127.0.0.1"],
    }
    with pytest.raises(listeners.ListenRefused, match=why):
        listeners.open_listeners(_plan(first, entry, public_url="https://a.b"))
    assert not (short / "first").exists()


def test_a_proxy_socket_needs_a_private_directory(short: Path) -> None:
    short.chmod(0o770)
    entry = {"address": f"unix:{short}/p", "trust": "proxy"}
    with pytest.raises(listeners.ListenRefused, match="proxy_proof"):
        listeners.open_listeners(_plan(entry))
    short.chmod(0o750)
    (bound,) = listeners.open_listeners(_plan(entry))
    bound.close()


def test_a_group_opens_the_socket_to_that_group(short: Path) -> None:
    name = grp.getgrgid(os.getgid()).gr_name
    (bound,) = listeners.open_listeners(_plan({"address": f"unix:{short}/g", "group": name}))
    try:
        info = os.stat(short / "g")
        assert stat.S_IMODE(info.st_mode) == 0o660 and info.st_gid == os.getgid()
    finally:
        bound.close()
    with pytest.raises(listeners.ListenRefused, match="no group"):
        listeners.open_listeners(
            _plan({"address": f"unix:{short}/g", "group": "no-such-group-here"})
        )
    assert not (short / "g").exists()


def test_a_group_that_cannot_be_given_leaves_no_socket(short: Path, monkeypatch) -> None:
    def denied(*_args) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "chown", denied)
    name = grp.getgrgid(os.getgid()).gr_name
    with pytest.raises(listeners.ListenFailed, match="not permitted"):
        listeners.open_listeners(_plan({"address": f"unix:{short}/g", "group": name}))
    assert not (short / "g").exists()


def test_a_failed_bind_closes_what_was_opened(short: Path) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        entries = ({"address": f"unix:{short}/a"}, {"address": f"127.0.0.1:{port}"})
        with pytest.raises(listeners.ListenFailed):
            listeners.open_listeners(_plan(*entries))
    assert not (short / "a").exists()


@pytest.mark.parametrize("broken", ["missing", "garbage"])
def test_tls_files_that_do_not_work(short: Path, broken: str) -> None:
    cert, key = short / "c.pem", short / "k.pem"
    if broken == "garbage":
        cert.write_text("no certificate")
        key.write_text("no key")
    entry = {"address": "127.0.0.1:1", "tls_cert": str(cert), "tls_key": str(key)}
    with pytest.raises(listeners.ListenRefused, match=r"c\.pem"):
        listeners.open_listeners(_plan(entry))


def test_ipv6_loopback_and_the_wildcard_option(monkeypatch) -> None:
    bound = listeners.bind(listeners.parse("[::1]:0"))
    try:
        assert bound.sock.family == socket.AF_INET6
        assert bound.url == f"http://[::1]:{bound.listener.port}/"
    finally:
        bound.close()
    options = []

    class Fake(socket.socket):
        def setsockopt(self, *args) -> None:
            options.append(args)

        def bind(self, address) -> None:  # a wildcard is never really opened here
            raise OSError(errno.EACCES, "no")

    monkeypatch.setattr(socket, "socket", Fake)
    found = [(socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("::", 0, 0, 0))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: found)  # tests resolve loopback only
    with pytest.raises(listeners.ListenFailed):
        listeners.bind(listeners.parse("[::]:0"))
    assert (socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1) in options


def test_the_peer_of_a_unix_socket_is_in_the_scope(short: Path) -> None:
    seen: list = []

    async def app(scope, receive, send):
        seen.append(scope.get("actl.peer"))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def talk(sock_path: str, port: int) -> None:
        request = b"GET / HTTP/1.1\r\nHost: x\r\n\r\n"
        reader, writer = await asyncio.open_unix_connection(sock_path)
        writer.write(request * 3)  # pipelined, then one more on the same connection
        await writer.drain()
        for _ in range(3):
            await reader.readuntil(b"ok")
        writer.write(request)
        await reader.readuntil(b"ok")
        writer.close()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(request)
        await reader.readuntil(b"ok")
        writer.close()

    async def main() -> None:
        unix = listeners.bind(listeners.parse(f"unix:{short}/s"))
        tcp = listeners.bind(listeners.parse("127.0.0.1:0"))
        servers = [listeners.server(app, header_timeout=5) for _ in (unix, tcp)]
        tasks = [
            asyncio.create_task(server.serve(sockets=[item.sock]))
            for server, item in zip(servers, (unix, tcp), strict=True)
        ]
        while not all(server.started for server in servers):
            await asyncio.sleep(0.01)
        try:
            await asyncio.wait_for(talk(unix.listener.unix, tcp.listener.port), 10)
        finally:
            for server in servers:
                server.should_exit = True
            await asyncio.gather(*tasks)
            unix.close()

    asyncio.run(main())
    mine = {"pid": os.getpid(), "uid": os.getuid(), "gid": os.getgid()}
    assert seen == [mine] * 4 + [None]


def make_certificate(directory: Path) -> tuple[str, str]:
    """A self-signed certificate for localhost."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    names = x509.SubjectAlternativeName([x509.DNSName("localhost")])
    builder = x509.CertificateBuilder().subject_name(name).issuer_name(name)
    builder = builder.public_key(key.public_key()).serial_number(x509.random_serial_number())
    builder = builder.not_valid_before(now - datetime.timedelta(days=1))
    builder = builder.not_valid_after(now + datetime.timedelta(days=1))
    certificate = builder.add_extension(names, critical=False).sign(key, hashes.SHA256())
    cert_path, key_path = directory / "c.pem", directory / "k.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(cert_path), str(key_path)


def test_a_tls_listener_speaks_https(short: Path) -> None:
    cert, key = make_certificate(short)
    entry = {"address": "127.0.0.1:1", "tls_cert": cert, "tls_key": key}
    plan = _plan(entry)
    plan = dataclasses.replace(plan, listeners=(dataclasses.replace(plan.listeners[0], port=0),))

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": scope["scheme"].encode()})

    async def main() -> bytes:
        (bound,) = listeners.open_listeners(plan)
        assert bound.url.startswith("https://127.0.0.1:")
        server = listeners.server(app, header_timeout=5, tls=bound.tls)
        task = asyncio.create_task(server.serve(sockets=[bound.sock]))
        while not server.started:
            await asyncio.sleep(0.01)
        try:
            context = ssl.create_default_context(cafile=cert)
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", bound.listener.port, ssl=context, server_hostname="localhost"
            )
            writer.write(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            answer = await asyncio.wait_for(reader.read(), 10)
            writer.close()
            return answer
        finally:
            server.should_exit = True
            await task

    assert b"\r\nhttps\r\n" in asyncio.run(main())


def test_too_many_at_once_is_answered_with_the_security_headers() -> None:
    calls: list = []

    async def app(scope, receive, send):
        calls.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def get(port: int) -> bytes:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /x HTTP/1.1\r\nHost: x\r\n\r\n")
        answer = await asyncio.wait_for(reader.readuntil(b"}" if calls else b"ok"), 10)
        writer.close()
        return answer

    async def main() -> tuple[bytes, bytes]:
        bound = listeners.bind(listeners.parse("127.0.0.1:0"))
        server = listeners.server(app, header_timeout=30)
        server.config.limit_concurrency = 2
        task = asyncio.create_task(server.serve(sockets=[bound.sock]))
        while not server.started:
            await asyncio.sleep(0.01)
        try:
            port = bound.listener.port
            under = await get(port)
            while server.server_state.connections:
                await asyncio.sleep(0.01)
            _, idle = await asyncio.open_connection("127.0.0.1", port)  # fills the limit
            while not server.server_state.connections:
                await asyncio.sleep(0.01)
            over = await get(port)
            idle.close()
            return under, over
        finally:
            server.should_exit = True
            await task

    under, over = asyncio.run(main())
    assert under.startswith(b"HTTP/1.1 200") and calls == ["/x"]  # the second never got there
    head, _, body = over.partition(b"\r\n\r\n")
    lines = head.decode().lower().split("\r\n")
    assert lines[0] == "http/1.1 503 service unavailable"
    for name, value in (*listeners._STATIC, *listeners.SERVER_HEADERS):
        assert f"{name}: {value}".lower() in lines
    assert f"content-length: {len(body)}" in lines
    assert json.loads(body) == {"error": "the server is busy", "code": "busy"}


def test_uvicorn_still_has_what_the_guard_overrides() -> None:
    for name in (
        "connection_made",
        "connection_lost",
        "handle_events",
        "on_response_complete",
        "send_400_response",
    ):
        assert callable(getattr(H11Protocol, name, None)), f"uvicorn no longer has {name}"

    async def app(scope, receive, send):
        pass

    server = listeners.server(app, header_timeout=1)
    server.config.load()
    protocol = server.config.http_protocol_class
    assert issubclass(protocol, listeners.GuardedH11) and protocol.header_timeout == 1
    loop = asyncio.new_event_loop()
    try:
        from uvicorn.server import ServerState

        made = protocol(server.config, ServerState(), {}, _loop=loop)
        assert made.limit == 256 and made.limit_concurrency is None
        for attribute in ("conn", "cycle", "loop", "transport", "app", "connections", "tasks"):
            assert hasattr(made, attribute), f"uvicorn's protocol no longer has {attribute}"
    finally:
        loop.close()


def test_the_server_leaves_signals_alone_and_says_little() -> None:
    server = listeners.server(object(), header_timeout=1)
    config = server.config
    with server.capture_signals():
        pass
    assert (config.server_header, config.access_log, config.proxy_headers) == (False,) * 3
    assert (config.limit_concurrency, config.h11_max_incomplete_event_size) == (256, 16384)
    assert (config.timeout_keep_alive, config.timeout_graceful_shutdown) == (5, 2)
