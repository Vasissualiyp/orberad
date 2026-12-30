"""The request pipeline against a real socket, with routes made for the purpose."""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import socket
import time

import pytest

from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.testing.web import InProcessServer, ServerProcess, pair, raw_http
from agentctl_core.web.http import HttpError, Response

JSON = {"content-type": "application/json"}
FORGED = {
    "X-Forwarded-For": "192.0.2.7",
    "X-Real-IP": "192.0.2.7",
    "X-Forwarded-Host": "evil.example.com",
    "X-Forwarded-Proto": "https",
    "Tailscale-User-Login": "alice@example.com",
    "Cf-Access-Jwt-Assertion": "forged",
}


def _echo(req):
    return {"client": req.client, "origin": req.origin, "headers": dict(req.headers)}


def _login(req):
    from agentctl_core.auth.sessions import cookie_name, set_cookie
    from agentctl_core.auth.types import LoginContext

    context = LoginContext(req.origin, False, "localhost", req.listener, "none", req.client)
    token, _ = req.app.login.pair(req.json["code"], context, name=req.json.get("name"))
    cookie = set_cookie(cookie_name(req.app.instance, False), token, secure=False, max_age=60)
    return Response(200, b'{"ok":true}', headers={"set-cookie": cookie})


def _outbox(req):
    name = req.params["name"]
    if "%" in name or ".." in name:
        raise HttpError(400, "bad_request", "not a file name")
    return {"name": name}


def _planned(req):
    raise NotImplementedError("planned: groups")


def _boom(req):
    raise RuntimeError("secret-xyz")


async def _events(req):
    async def body():
        yield b"retry: 3000\n\n"
        while True:
            await asyncio.sleep(0.05)
            yield b": keepalive\n\n"

    return Response.sse(body())


class _Routes:
    id = "test.routes"
    owner = "core"

    def register(self, api):
        read = Policy(role="viewer", body="none")
        act = Policy(max_body=1000, audit="agent.send")
        for method, path, handler, policy in (
            ("GET", "/api/thing", lambda req: {"ok": True}, read),
            ("POST", "/api/thing", lambda req: {"got": req.json}, act),
            ("POST", "/api/echo", _echo, Policy()),
            ("GET", "/api/echo", _echo, read),
            ("GET", "/api/nothing", lambda req: None, read),
            ("GET", "/api/agents/{ref}/outbox/{name}", _outbox, read),
            ("GET", "/api/planned", _planned, read),
            ("GET", "/api/boom", _boom, read),
            ("GET", "/api/events", _events, Policy(role="viewer", body="none", stream=True)),
            ("POST", "/login/pair", _login, Policy(role="public", rate="pair")),
            ("GET", "/static/{path...}", lambda req: {"path": req.params["path"]}, _PUBLIC),
            (
                "GET",
                "/static/b/{build}/{path...}",
                lambda req: {"path": req.params["path"]},
                _PUBLIC,
            ),
        ):
            api.points.contribute("core.routes", Route(method, path, handler, policy))


_PUBLIC = Policy(role="public", body="none")


@pytest.fixture
def server():
    with InProcessServer([_Routes()], settings=_settings()) as running:
        yield running


def _settings() -> dict:
    return {"web": {"header_timeout_s": 1, "body_timeout_s": 1}}


@pytest.fixture
def owner(server):
    return server.session()


def _head(server, request: str, *headers: str, host: str | None = None) -> bytes:
    lines = [request, f"Host: {host or f'127.0.0.1:{server.port}'}", *headers]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


def _status(found: bytes) -> int:
    return int(found.split(b" ", 2)[1])


def _code(found: bytes) -> str:
    return json.loads(found.partition(b"\r\n\r\n")[2])["code"]


@pytest.mark.parametrize("host", ["evil.example.com", "evil.example.com:{port}", "127.0.0.1:0"])
def test_host_rebinding_is_stopped(server, owner, host: str) -> None:
    host = host.format(port=server.port)
    found = owner.raw("GET", "/api/thing", headers={**owner.headers(), "host": host})
    assert (found.status, found.json()["code"]) == (421, "bad_host")


def test_a_forward_from_another_port_works_and_a_page_on_another_port_does_not(owner) -> None:
    """`ssh -L 9001:localhost:8790`: the browser names the port of its own machine."""
    forwarded = {**owner.headers(), "host": "localhost:9001", "origin": "http://localhost:9001"}
    assert owner.raw("GET", "/api/thing", headers=forwarded).status == 200
    assert owner.raw("POST", "/api/thing", b"{}", {**forwarded, **JSON}).status == 200
    for origin in (
        "http://localhost:9002",
        "http://localhost",
        "http://127.0.0.1:9001",
        "https://localhost:9001",
        "null",
    ):
        sent = {**forwarded, **JSON, "origin": origin, "sec-fetch-site": "same-site"}
        found = owner.raw("POST", "/api/thing", b"{}", sent)
        assert (found.status, found.json()["code"]) == (403, "csrf"), origin


@pytest.mark.parametrize(
    "change",
    [
        {"origin": None},
        {"origin": "http://evil.example.com"},
        {"sec-fetch-site": "cross-site"},
        {"x-actl-csrf": None},
    ],
)
def test_cross_site_posts_are_refused(owner, change: dict) -> None:
    sent = {**owner.headers(), **change}
    sent = {k: v for k, v in sent.items() if v is not None}
    found = owner.raw("POST", "/api/thing", b"{}", sent)
    assert (found.status, found.json()["code"]) == (403, "csrf")


def test_the_same_post_from_this_site_passes(owner) -> None:
    assert owner.post("/api/thing", {"a": 1}).json() == {"got": {"a": 1}}


def test_a_viewer_cannot_send(server) -> None:
    viewer = server.session(role="viewer")
    found = viewer.post("/api/thing", {})
    assert (found.status, found.json()["code"]) == (403, "viewer")
    assert viewer.get("/api/thing").status == 200


def test_a_body_over_the_limit_is_refused_without_reading_it(server, owner) -> None:
    sent = owner.headers()
    started = time.monotonic()
    found = raw_http(
        server.port,
        _head(
            server,
            "POST /api/thing HTTP/1.1",
            *(f"{k}: {v}" for k, v in sent.items()),
            "Content-Length: 100000",
        ),
    )
    assert (_status(found), _code(found)) == (413, "too_large")
    assert time.monotonic() - started < 0.9  # before the body timeout, and the server closed


def test_a_chunked_body_is_refused(server) -> None:
    head = _head(server, "POST /api/thing HTTP/1.1", "Transfer-Encoding: chunked")
    found = raw_http(server.port, head + b"2\r\n{}\r\n0\r\n\r\n")
    assert (_status(found), _code(found)) == (411, "length_required")


@pytest.mark.parametrize(
    "extra", [[f"x-{n}: 1" for n in range(101)], ["x-big: " + "a" * 17 * 1024]]
)
def test_too_many_or_too_large_headers(server, extra: list[str]) -> None:
    head = _head(server, "GET /api/thing HTTP/1.1", "Connection: close", *extra)
    found = raw_http(server.port, head)
    assert (_status(found), _code(found)) == (431, "headers_too_large")


def test_a_large_head_in_pieces_is_431_too(server) -> None:
    with socket.create_connection(("127.0.0.1", server.port), timeout=5) as sock:
        sock.sendall(b"GET / HTTP/1.1\r\nx-big: " + b"a" * 9000)
        time.sleep(0.05)  # two reads on the server's side
        sock.sendall(b"a" * 9000)
        found = sock.recv(65536)
    assert (_status(found), _code(found)) == (431, "headers_too_large")


@pytest.mark.parametrize("partial", [b"", b"GET /api/thing HTTP/1.1\r\nHost: x\r\n"])
def test_an_unfinished_head_is_cut_off_while_others_are_served(server, owner, partial) -> None:
    with socket.create_connection(("127.0.0.1", server.port), timeout=10) as slow:
        slow.sendall(partial)
        started = time.monotonic()
        assert owner.get("/api/thing").status == 200
        assert time.monotonic() - started < 0.9
        assert slow.recv(100) == b""
        assert 0.8 < time.monotonic() - started < 5


def test_the_head_limit_runs_again_after_an_answer(server, owner) -> None:
    head = _head(server, "GET /static/a HTTP/1.1")
    with socket.create_connection(("127.0.0.1", server.port), timeout=10) as sock:
        sock.sendall(head)
        first = b""
        while not first.endswith(b'{"path":"a"}'):
            first += sock.recv(4096)
        assert _status(first) == 200
        sock.sendall(b"GET /static/a HTTP/1.1\r\n")  # the second head never ends
        started = time.monotonic()
        assert sock.recv(4096) == b""
        assert 0.8 < time.monotonic() - started < 4


def test_an_unfinished_body_is_408(server, owner) -> None:
    head = _head(
        server,
        "POST /api/thing HTTP/1.1",
        *(f"{k}: {v}" for k, v in owner.headers().items()),
        "Content-Length: 50",
    )
    found = raw_http(server.port, head + b"{", timeout=10)
    assert (_status(found), _code(found)) == (408, "timeout")


def test_forwarded_and_identity_headers_are_ignored(owner, server) -> None:
    for found in (
        owner.get("/api/echo", FORGED),
        owner.post("/api/echo", {}, FORGED),
    ):
        seen = found.json()
        assert seen["client"] == "127.0.0.1"
        assert seen["origin"] == f"http://127.0.0.1:{server.port}"
        assert not {k.lower() for k in FORGED} & set(seen["headers"])


@pytest.mark.parametrize(
    "path",
    [
        "/static/../pyproject.toml",
        "/static/%2e%2e/x",
        "/static/b/0123456789/..%2f..%2fx",
        "/static/x%00",
        "/static/a\\b",
        "/api/agents/claude-a/outbox/..%2Fx",
    ],
)
def test_paths_that_climb_are_404(server, path: str) -> None:
    head = _head(server, f"GET {path} HTTP/1.1", "Connection: close")
    found = raw_http(server.port, head)
    assert (_status(found), _code(found)) == (404, "not_found")


def test_a_name_that_is_still_encoded_reaches_the_handler_once_decoded(owner) -> None:
    found = owner.get("/api/agents/claude-a/outbox/..%252Fx")
    assert (found.status, found.json()["code"]) == (400, "bad_request")


def test_the_ninth_stream_of_a_device_is_refused(server, owner) -> None:
    streams = [owner.stream("/api/events") for _ in range(8)]
    try:
        assert [s.status for s in streams] == [200] * 8
        ninth = owner.get("/api/events")
        assert (ninth.status, ninth.json()["code"]) == (429, "streams")
        assert server.session().stream("/api/events").status == 200  # another device
        streams.pop().connection.close()
        deadline = time.monotonic() + 5
        while (again := owner.stream("/api/events")).status == 429:
            again.connection.close()
            assert time.monotonic() < deadline
            time.sleep(0.05)
        streams.append(again)
    finally:
        for stream in streams:
            stream.connection.close()


def test_unknown_paths_methods_and_planned_routes(owner) -> None:
    missing = owner.get("/api/none")
    assert (missing.status, missing.json()["code"]) == (404, "not_found")
    wrong = owner.raw("DELETE", "/api/thing", headers=owner.headers())
    assert (wrong.status, wrong.headers["allow"]) == (405, "GET, POST")
    planned = owner.get("/api/planned")
    assert (planned.status, planned.json()["code"]) == (501, "planned")


def test_an_internal_error_says_nothing_and_is_logged(owner, caplog) -> None:
    with caplog.at_level(logging.ERROR, logger="actl"):
        found = owner.get("/api/boom")
    body = found.json()
    assert found.status == 500 and set(body) == {"error", "code", "id"}
    assert (body["error"], body["code"]) == ("internal error", "internal")
    assert len(body["id"]) == 8 and int(body["id"], 16) >= 0
    assert b"Traceback" not in found.body and b"secret-xyz" not in found.body
    [record] = [r for r in caplog.records if body["id"] in r.getMessage()]
    assert "secret-xyz" in record.exc_text and "Traceback" in record.exc_text


def _every_answer(server, owner) -> dict[int, bytes]:
    """One answer of each status, as received."""
    session = [f"{k}: {v}" for k, v in owner.headers().items()]
    viewer = [f"{k}: {v}" for k, v in server.session(role="viewer").headers().items()]

    def ask(request: str, *headers: str, body: bytes = b"", host: str | None = None) -> bytes:
        head = _head(server, request, "Connection: close", *headers, host=host)
        return raw_http(server.port, head + body, timeout=10)

    found = [
        ask("GET /api/thing HTTP/1.1", *session),
        ask("GET /api/nothing HTTP/1.1", *session),
        ask("GET /api/thing HTTP/1.1"),
        ask("POST /api/thing HTTP/1.1", *viewer, "Content-Length: 2", body=b"{}"),
        ask("GET /none HTTP/1.1"),
        ask("PUT /api/thing HTTP/1.1"),
        ask("POST /api/thing HTTP/1.1", *session, "Content-Length: 9", body=b"{"),
        ask("POST /api/thing HTTP/1.1", *session),
        ask("POST /api/thing HTTP/1.1", *session, "Content-Length: 99999"),
        ask("GET /api/thing HTTP/1.1", host="example.com"),
        ask("GET /api/thing HTTP/1.1", *[f"x-{n}: 1" for n in range(101)]),
        ask("GET /api/boom HTTP/1.1", *session),
        ask("GET /api/planned HTTP/1.1", *session),
        raw_http(server.port, b"this is not http\r\n\r\n"),
    ]
    streams = [owner.stream("/api/events") for _ in range(8)]
    found.append(ask("GET /api/events HTTP/1.1", *session))
    for stream in streams:
        stream.connection.close()
    return {_status(answer): answer for answer in found}


def test_every_answer_has_the_security_headers_and_names_no_software(server, owner) -> None:
    answers = _every_answer(server, owner)
    expected = {200, 204, 400, 401, 403, 404, 405, 408, 411, 413, 421, 429, 431, 500, 501}
    assert set(answers) == expected
    for status, answer in answers.items():
        head = answer.partition(b"\r\n\r\n")[0].lower()
        assert b"content-security-policy: default-src 'none'" in head, status
        assert head.count(b"x-content-type-options: nosniff") == 1, status
        assert head.count(b"referrer-policy: no-referrer") == 1, status
        assert b"cross-origin-opener-policy: same-origin" in head, status
        assert b"\r\nserver:" not in head, status
        for name in (b"uvicorn", b"starlette", b"python"):
            assert name not in head, status
            if status >= 400:
                assert name not in answer.lower(), status
    assert b"cache-control: no-store" in answers[400].lower()


def test_the_log_of_a_pairing_and_a_post_holds_no_secret(tmp_path) -> None:
    env = {"ACTL_LOG": "debug"}
    with ServerProcess(env=env) as server:
        session = pair(server.url, server.pair_link)
        session.post("/api/watch", {"agents": []})
        session.post("/api/agents/claude-none/send", {"text": "hello"})
        code = server.pair_link.partition("#pair=")[2]
        secrets = [session.token, code, code.replace("-", ""), _csrf(session)]
    logs = server.stderr
    for secret in secrets:
        assert secret not in logs


def _csrf(session) -> str:
    return session.headers()["x-actl-csrf"]


@pytest.fixture
def program():
    """The whole server with its real API."""
    with ServerProcess() as running:
        yield running


def test_revoking_a_device_ends_its_stream_with_a_last_frame(program) -> None:
    session = pair(program.url, program.pair_link)
    device = session.get("/api/session").json()["device"]["id"]
    stream = session.stream("/api/events", timeout=10)
    assert stream.status == 200
    assert stream.readline()  # open
    started = time.monotonic()
    session.post(f"/api/devices/{device}/revoke", {"confirm_self": True})
    try:
        rest = stream.read()
    except http.client.IncompleteRead as error:
        rest = error.partial
    assert time.monotonic() - started < 1.0
    last = rest.strip().split(b"\n\n")[-1]
    assert b"event: device" in last and b'"revoked":true' in last


def test_the_real_backend_has_every_route(program) -> None:
    # A planned route is 501 (tests/unit/web/routes); the whole server has none left.
    session = pair(program.url, program.pair_link)
    found = session.get("/api/workspaces")
    assert found.status == 200 and found.json()["workspaces"] == []
