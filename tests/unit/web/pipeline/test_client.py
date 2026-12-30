import pytest

from agentctl_core.testing.web import exchange
from agentctl_core.web.pipeline import client


@pytest.mark.parametrize(
    "name",
    [
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-real-ip",
        "x_forwarded_for",
        "forwarded",
        "tailscale-user-login",
        "cf-access-jwt-assertion",
        "cf-connecting-ip",
        "remote-user",
        "x-remote-user",
        "x-auth-request-user",
        "x-authentik-username",
        "x-webauth-user",
    ],
)
def test_claims_about_the_caller_are_dropped(name: str) -> None:
    ex = exchange(headers={name: "alice", "user-agent": "t"}, peer="127.0.0.1")
    assert client.stage(ex) is None
    assert name not in ex.headers
    assert ex.headers["user-agent"] == "t"
    assert ex.client == "127.0.0.1"
