"""Every exposure class against every set of sign-in methods, enrolled or not."""

from __future__ import annotations

import pytest

from agentctl_core.auth import exposure
from agentctl_core.auth.exposure import TAILNET_V4, Enrolled
from agentctl_core.kernel.config import Config

TS = str(TAILNET_V4[7])
TS_DOMAIN = "." + exposure.TAILNET_SUFFIX
NAME = "box1.example-tailnet" + TS_DOMAIN
TLS = {"tls_cert": "/c.pem", "tls_key": "/k.pem"}

# class -> (listener, public_url)
SERVERS = {
    "local": ({"address": "127.0.0.1:8790"}, ""),
    "tailnet": ({"address": f"{TS}:8790", **TLS}, f"https://{NAME}"),
    "lan": ({"address": "192.0.2.10:8790", **TLS}, ""),
    "public": ({"address": "unix:/a", "trust": "proxy"}, "https://agents.example.com"),
    # a proxy over loopback TCP, proven by its address and a secret, behind TLS at the proxy
    "public-tcp": (
        {"address": "127.0.0.1:8790", "trust": "proxy", "proxy_secret_file": "/s"}
        | {"proxy_peers": ["127.0.0.1"]},
        "https://agents.example.com",
    ),
}
# the host of the public URL where there is one
HOSTS = {"tailnet": NAME, "public": "agents.example.com"}
METHODS = (
    "none",
    "pairing",
    "passkey-public",
    "passkey-localhost",
    "password",
    "password-totp",
    "tailscale",
    "sso",
)
# What each class starts with, written out: it is not computed from the rules under test.
STARTS = {
    "local": set(METHODS),
    "tailnet": {"pairing", "passkey-public", "tailscale"},
    "lan": {"pairing", "password", "password-totp", "tailscale", "sso"},
    "public": {"passkey-public", "password-totp", "sso"},
}


def enrolled(method: str, cls: str) -> Enrolled:
    return {
        "none": Enrolled(),
        "pairing": Enrolled(owner_devices=1),
        "passkey-public": Enrolled(passkey_rp_ids=(HOSTS.get(cls, "agents.example.com"),)),
        "passkey-localhost": Enrolled(passkey_rp_ids=("localhost",)),
        "password": Enrolled(password=True),
        "password-totp": Enrolled(password=True, totp=True),
        "tailscale": Enrolled(identities=1),
        "sso": Enrolled(sso=1),
    }[method]


@pytest.mark.parametrize("is_enrolled", [True, False])
@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("server", SERVERS)
def test_the_matrix(server: str, method: str, is_enrolled: bool) -> None:
    listen, url = SERVERS[server]
    cls = server.partition("-")[0]
    settings = Config({"web": {"listen": [listen], "public_url": url}})
    plan = exposure.classify(settings, tailnet_ips=(TS,), own_uid=1000)
    assert plan.cls == cls
    found = enrolled(method, cls) if is_enrolled else Enrolled()
    problems = exposure.check(plan, found)
    starts = cls == "local" or (is_enrolled and method in STARTS[cls])
    assert [p.code for p in problems] == ([] if starts else ["no_method"])
