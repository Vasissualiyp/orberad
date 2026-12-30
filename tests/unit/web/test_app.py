import json

import pytest

from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.testing.web import InProcessServer, raw_http
from agentctl_core.web import app
from agentctl_core.web.http import Response

ROUTES = [
    ("GET", "/api/agents/{ref}"),
    ("POST", "/api/agents/{ref}/send"),
    ("GET", "/api/agents/{ref}/outbox/{name}"),
    ("GET", "/api/settings/schema"),
    ("GET", "/api/settings/{name}"),
    ("GET", "/static/{path...}"),
    ("GET", "/static/b/{build}/{path...}"),
    ("GET", "/static/x/{owner}/{path...}"),
    ("GET", "/app/{path...}"),
    ("GET", "/"),
    ("POST", "/api/settings"),
    ("GET", "/api/settings"),
]


def _table() -> app.RouteTable:
    return app.RouteTable([Route(m, p, lambda req: None, Policy()) for m, p in ROUTES])


@pytest.mark.parametrize(
    ("method", "path", "route", "params"),
    [
        ("GET", "/api/agents/claude-a", "/api/agents/{ref}", {"ref": "claude-a"}),
        ("GET", "/api/agents/box1/claude-a", "/api/agents/{ref}", {"ref": "box1/claude-a"}),
        (
            "POST",
            "/api/agents/box1/claude-a/send",
            "/api/agents/{ref}/send",
            {"ref": "box1/claude-a"},
        ),
        ("POST", "/api/agents/claude-a/send", "/api/agents/{ref}/send", {"ref": "claude-a"}),
        (
            "GET",
            "/api/agents/box1/claude-a/outbox/f.txt",
            "/api/agents/{ref}/outbox/{name}",
            {"ref": "box1/claude-a", "name": "f.txt"},
        ),
        ("GET", "/api/settings/schema", "/api/settings/schema", {}),
        ("GET", "/api/settings/other", "/api/settings/{name}", {"name": "other"}),
        ("GET", "/static/css/a.css", "/static/{path...}", {"path": "css/a.css"}),
        (
            "GET",
            "/static/b/12ab/a.js",
            "/static/b/{build}/{path...}",
            {"build": "12ab", "path": "a.js"},
        ),
        (
            "GET",
            "/static/x/plug/a.js",
            "/static/x/{owner}/{path...}",
            {"owner": "plug", "path": "a.js"},
        ),
        ("GET", "/static/b", "/static/{path...}", {"path": "b"}),
        ("GET", "/app/agents/box1/claude-a", "/app/{path...}", {"path": "agents/box1/claude-a"}),
        ("GET", "/", "/", {}),
    ],
)
def test_precedence(method: str, path: str, route: str, params: dict) -> None:
    found = _table().match(method, path)
    assert found.route is not None and found.route.path == route
    assert found.params == params


@pytest.mark.parametrize(
    ("method", "path", "status", "allow"),
    [
        ("GET", "/api/agents/box1/claude-a/send", 405, ("POST",)),
        ("DELETE", "/api/settings", 405, ("GET", "POST")),
        ("POST", "/", 405, ("GET",)),
        ("GET", "/nothing", 404, ()),
        ("GET", "/api/agents", 404, ()),
        ("GET", "/api/agents/a/b/c", 404, ()),
        ("GET", "/api/agents/claude-a/", 404, ()),
        ("GET", "/app", 404, ()),
        ("GET", "", 404, ()),
    ],
)
def test_no_route(method: str, path: str, status: int, allow: tuple) -> None:
    found = _table().match(method, path)
    assert (found.status, found.allow) == (status, allow)


@pytest.mark.parametrize(
    "raw",
    [
        b"/static/../pyproject.toml",
        b"/static/%2e%2e/x",
        b"/static/b/1/..%2f..%2fx",
        b"/static/x%00",
        b"/static/a\\b",
        b"/static/a%5cb",
        b"//x",
        b"/a%2f%2fb",
        b"/a%0ab",
        b"/a%ff",
        b"*",
        b"http://example.com/",
    ],
)
def test_refused_paths(raw: bytes) -> None:
    assert app.normalise(raw) == ""


def test_paths_are_decoded_once() -> None:
    assert app.normalise(b"/a%20b/%252e%252e") == "/a b/%2e%2e"
    assert app.normalise(b"/a..b/x.") == "/a..b/x."


def test_duplicate_headers_are_joined() -> None:
    raw = [(b"Accept", b"a"), (b"accept", b"b"), (b"cookie", b"x=1"), (b"Cookie", b"y=2")]
    headers, count, size, _ = app.read_headers(raw)
    assert headers == {"accept": "a, b", "cookie": "x=1; y=2"}
    assert count == 4 and size > 16


def test_repeated_names_are_reported_with_underscores_read_as_dashes() -> None:
    raw = [
        (b"Tailscale-User-Login", b"a"),
        (b"tailscale_user_login", b"b"),
        (b"cookie", b"x=1"),
        (b"cookie", b"y=2"),
        (b"x-one", b"1"),
        (b"X-Two", b"1"),
        (b"x-two", b"2"),
    ]
    assert app.read_headers(raw)[3] == frozenset({"tailscale-user-login", "x-two"})


def test_every_cookie_is_its_own_line_and_nothing_else_sets_one() -> None:
    response = Response(
        headers={"set-cookie": "lost=1", "x-a": "b"},
        cookies=["a=1; HttpOnly", "b=2\r\nx-evil: 1", "c=3\n", "d=4\0", "e=5"],
    )
    found = app._wire_headers(response, 0)
    assert [v for n, v in found if n == b"set-cookie"] == [b"a=1; HttpOnly", b"e=5"]
    assert not any(n == b"x-evil" for n, _ in found)


def _echo(req):
    return {"accept": req.headers.get("accept"), "q": req.query.get("q")}


def _chunks(req):
    return Response.stream(iter([b"ab", b"cd"]), content_type="text/plain", filename="a b.txt")


class _Routes:
    id = "test.routes"
    owner = "core"

    def register(self, api):
        viewer = Policy(role="public", body="none")
        for path, handler in (
            ("/echo", _echo),
            ("/chunks", _chunks),
            ("/cookies", lambda req: Response(cookies=["a=1", "b=2"])),
            ("/who", lambda req: {"trust": req.trust, "port": req.client_port}),
            ("/bad-header", lambda req: Response(headers={"x-a": "1\r\nx-b: 2"})),
        ):
            api.points.contribute("core.routes", Route("GET", path, handler, viewer))


@pytest.fixture
def server():
    with InProcessServer([_Routes()]) as running:
        yield running


def test_over_a_socket(server) -> None:
    session = server.session()
    found = session.raw("GET", "/echo?q=1&q=%C3%A9&q=", headers={"accept": "a"})
    assert found.json() == {"accept": "a", "q": ["1", "é", ""]}
    assert found.headers["content-length"] == str(len(found.body))


def test_two_cookies_arrive_as_two_lines(server) -> None:
    assert server.session().raw("GET", "/cookies").cookies == ["a=1", "b=2"]


def test_a_handler_learns_the_trust_of_its_listener(server) -> None:
    assert server.session().raw("GET", "/who").json() == {"trust": "none", "port": 0}


def test_a_streaming_iterator_response(server) -> None:
    found = server.session().raw("GET", "/chunks")
    assert found.body == b"abcd"
    assert found.headers["transfer-encoding"] == "chunked"
    assert found.headers["content-disposition"].startswith("attachment; filename=")


def test_a_header_with_a_line_break_is_left_out(server) -> None:
    found = server.session().raw("GET", "/bad-header")
    assert found.status == 200 and "x-b" not in found.headers and "x-a" not in found.headers


@pytest.mark.parametrize(
    "extra", [b"".join(b"x-%d: 1\r\n" % n for n in range(101)), b"x-big: " + b"a" * 17000 + b"\r\n"]
)
def test_too_many_headers_are_431(server, extra: bytes) -> None:
    head = b"GET /echo HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nConnection: close\r\n" % server.port
    found = raw_http(server.port, head + extra + b"\r\n")
    assert found.startswith(b"HTTP/1.1 431"), found[:100]
    assert b"content-security-policy" in found
    assert json.loads(found.partition(b"\r\n\r\n")[2])["code"] == "headers_too_large"


def test_a_stream_that_fails_is_cut_off_and_logged(server, caplog) -> None:
    def parts():
        yield b"ab"
        raise RuntimeError("token=abc123 broke")

    route = Route(
        "GET",
        "/broken",
        lambda req: Response.stream(parts(), content_type="text/plain"),
        Policy(role="public", body="none"),
    )
    server.running.servers[0].config.app.table = app.RouteTable([route])
    head = b"GET /broken HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n" % server.port
    with caplog.at_level("ERROR", logger="actl"):
        found = raw_http(server.port, head)
    assert found.startswith(b"HTTP/1.1 200") and b"ab" in found
    assert not found.endswith(b"0\r\n\r\n")  # the chunked body was never finished
    assert "a streamed answer failed" in caplog.text
