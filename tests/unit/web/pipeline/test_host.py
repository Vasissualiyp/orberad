import pytest

from agentctl_core.testing.web import exchange, fake_context
from agentctl_core.web.pipeline import host


@pytest.mark.parametrize(
    ("value", "origin"),
    [
        ("127.0.0.1:8790", "http://127.0.0.1:8790"),
        ("localhost:8790", "http://localhost:8790"),
        ("LocalHost:8790", "http://localhost:8790"),
        ("[::1]:8790", "http://[::1]:8790"),
        # a forward from another port of the browser's machine
        ("127.0.0.1:1", "http://127.0.0.1:1"),
        ("localhost:9001", "http://localhost:9001"),
        ("[::1]:65535", "http://[::1]:65535"),
        ("127.0.0.1", "http://127.0.0.1"),
        ("localhost:80", "http://localhost"),
    ],
)
def test_loopback_names_with_any_port(value: str, origin: str) -> None:
    ex = exchange(headers={"host": value})
    assert host.stage(ex) is None
    assert ex.origin == origin


@pytest.mark.parametrize(
    "value",
    [
        "evil.example.com",
        "evil.example.com:8790",
        "127.0.0.1:0",
        "127.0.0.1:65536",
        "127.0.0.2:8790",
        "0.0.0.0:8790",
        "localhost.example.com:8790",
        "127.0.0.1:8790.example.com",
        "user@127.0.0.1:8790",
        "192.0.2.10:8790",
        "",
    ],
)
def test_anything_else_is_refused(value: str) -> None:
    response = host.stage(exchange(headers={"host": value}))
    assert response is not None and response.status == 421
    assert b'"bad_host"' in response.body


@pytest.mark.parametrize(
    ("url", "value", "origin"),
    [
        ("https://agents.example.com", "agents.example.com", "https://agents.example.com"),
        ("https://agents.example.com", "agents.example.com:443", "https://agents.example.com"),
        ("https://agents.example.com:8443/", "agents.example.com:8443", None),
        ("http://box1.example.com:9000", "box1.example.com:9000", None),
    ],
)
def test_the_public_url_is_accepted(url: str, value: str, origin: str | None) -> None:
    ex = exchange(headers={"host": value}, context=fake_context(public_url=url))
    assert host.stage(ex) is None
    assert ex.origin == (origin or url.rstrip("/"))


def test_the_public_name_on_another_port_is_refused() -> None:
    context = fake_context(public_url="https://agents.example.com")
    ex = exchange(headers={"host": "agents.example.com:8790"}, context=context)
    assert host.stage(ex).status == 421


def test_a_unix_socket_takes_loopback_names_with_any_port() -> None:
    assert host.origin_of("localhost", port=0, own="", unix=True, public_url=None)
    assert host.origin_of("example.com", port=0, own="", unix=True, public_url=None) is None


def test_a_listener_that_is_not_on_loopback_does_not_take_loopback_names() -> None:
    def origin(value: str) -> str | None:
        return host.origin_of(value, port=8790, own="192.0.2.10", unix=False, public_url=None)

    assert origin("192.0.2.10:8790") == "http://192.0.2.10:8790"
    assert origin("192.0.2.10:9001") is None
    assert origin("localhost:8790") is None


@pytest.mark.parametrize(
    ("own", "value", "url", "origin"),
    [
        ("127.0.0.1", "127.0.0.1:8790", None, "https://127.0.0.1:8790"),
        ("127.0.0.1", "localhost", None, "https://localhost"),
        ("192.0.2.10", "192.0.2.10:8790", None, "https://192.0.2.10:8790"),
        ("192.0.2.10", "192.0.2.10", None, None),
        (
            "192.0.2.10",
            "agents.example.com",
            "https://agents.example.com",
            "https://agents.example.com",
        ),
        ("192.0.2.10", "agents.example.com", "http://agents.example.com", None),
    ],
)
def test_a_listener_that_speaks_tls_has_https_origins(own, value, url, origin) -> None:
    found = host.origin_of(value, port=8790, own=own, unix=False, public_url=url, tls=True)
    assert found == origin
