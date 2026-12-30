"""A redirect provider from a plugin, through the server: the way there, back, and every refusal."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest
from tests.integration.exposure.sample_redirect import ISSUER, SUB, SampleSso

from agentctl_core.auth.audit import Audit
from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.identities import Identities
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.web import HttpSession, InProcessServer, ServerProcess, StubBackend
from agentctl_core.web.assets import AssetIndex
from agentctl_core.web.contrib import WebCore
from agentctl_core.web.pages import Pages
from agentctl_core.web.routes.contrib import ApiRoutes

HERE = Path(__file__).parent
SUBJECT = f"{ISSUER} {SUB}"


# The tests may run inside an agent, which `actl` would find among the parents of the process
# and refuse. This starts a person's command, which looks no further than ACTL_AGENT.
PERSON = (
    "import sys\n"
    "from agentctl_core.agents import rails\n"
    "rails._under_harness = lambda pid, proc: False\n"
    "from agentctl_core.entry import main\n"
    "sys.exit(main(sys.argv[1:]))\n"
)


def _with_the_sample() -> dict[str, str]:
    """The environment of a process that loads the sample plugin."""
    path = [str(HERE), os.environ.get("PYTHONPATH", "")]
    return {"ACTL_CONTRIB": "sample_redirect:CONTRIBUTOR", "PYTHONPATH": os.pathsep.join(path)}


class Backend(StubBackend):
    """Enough for /api/session."""

    def hosts(self) -> list[Any]:
        return []


class Sso:
    def __init__(self) -> None:
        self.plugin = SampleSso()
        contributors = [Auth(), WebCore(), ApiRoutes(), Pages(), self.plugin]
        self.server = InProcessServer(contributors, Backend())
        points = self.server.booted.points
        self.server.context.assets = AssetIndex.build(points.items("core.assets"))
        self.browser = HttpSession(self.server.url)

    def list_owner(self) -> None:
        Identities(Paths.from_env()).add("sample-sso", SUBJECT, by="cli")

    def authorise(self) -> dict[str, str]:
        """Begin, follow the redirect to the provider, and return what it sends back with."""
        begun = self.browser.post("/login/sample-sso/begin", {})
        assert begun.status == 200, begun.body
        sent = self.browser.get(begun.json()["redirect"])
        assert sent.status == 302
        back = urlsplit(sent.headers["location"])
        assert back.path == "/login/sample-sso/callback"
        page = self.browser.get(sent.headers["location"])
        assert page.status == 200
        assert page.headers["content-type"].startswith("text/html")
        assert b"login/main.js" in page.body
        return dict(parse_qsl(back.query))

    def verify(self, body: Any, **headers: str) -> tuple[int, list[str], bytes]:
        parts = urlsplit(self.server.url)
        connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
        sent = {"origin": self.browser.origin, "content-type": "application/json", **headers}
        connection.request("POST", "/login/sample-sso/verify", json.dumps(body), sent)
        reply = connection.getresponse()
        found = reply.status, reply.headers.get_all("set-cookie") or [], reply.read()
        connection.close()
        return found


@pytest.fixture
def sso() -> Iterator[Sso]:
    found = Sso()
    yield found
    found.server.stop()


def test_there_and_back(sso) -> None:
    sso.list_owner()
    status, cookies, _ = sso.verify(sso.authorise())
    assert status == 200
    (session,) = [c for c in cookies if "Max-Age=0" not in c]
    assert "SameSite=Strict" in session and "HttpOnly" in session
    sso.browser.cookie = session.partition(";")[0]
    sso.browser.token = sso.browser.cookie.partition("=")[2]
    found = sso.browser.get("/api/session")
    assert found.status == 200
    assert found.json()["device"]["method"] == "sample-sso"
    assert found.json()["device"]["subject"] == SUBJECT


def test_another_site_cannot_finish_it(sso) -> None:
    sso.list_owner()
    back = sso.authorise()
    status, cookies, _ = sso.verify(back, **{"sec-fetch-site": "cross-site"})
    assert (status, cookies) == (403, [])
    status, cookies, _ = sso.verify(back, origin="https://evil.example.com")
    assert (status, cookies) == (403, [])


def test_a_state_works_once(sso) -> None:
    sso.list_owner()
    back = sso.authorise()
    assert sso.verify(back)[0] == 200
    status, cookies, _ = sso.verify(back)
    assert (status, cookies) == (403, [])


@pytest.mark.parametrize(
    ("claims", "alg"),
    [
        ({"aud": "another-app"}, "RS256"),
        ({"iss": "https://evil.example.com"}, "RS256"),
        ({"nonce": "not ours"}, "RS256"),
        ({"exp": 1}, "RS256"),
        ({}, "none"),
        ({}, "HS256"),
    ],
)
def test_bad_tokens(sso, claims, alg) -> None:
    sso.list_owner()
    sso.plugin.sso.idp.claims, sso.plugin.sso.idp.alg = claims, alg
    status, cookies, body = sso.verify(sso.authorise())
    assert (status, cookies) == (403, [])
    assert json.loads(body)["code"] == "denied"


def test_only_a_listed_subject(sso) -> None:
    status, cookies, _ = sso.verify(sso.authorise())
    assert (status, cookies) == (403, [])
    lines = Audit(Paths.from_env()).tail()
    assert "not_owner" in [line["code"] for line in lines if line["action"] == "login"]
    environment = {**os.environ, **_with_the_sample()}
    command = [sys.executable, "-P", "-c", PERSON, "web", "login"]
    subprocess.run(
        [*command, "add", "identity", "sample-sso", SUBJECT],
        env=environment,
        check=True,
        capture_output=True,
        timeout=60,
    )
    assert sso.verify(sso.authorise())[0] == 200


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__("agents.example.com", timeout=10)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(10)
        self.sock.connect(self.path)


def _post(connection: http.client.HTTPConnection, host: str, origin: str) -> int:
    headers = {
        "host": host,
        "origin": origin,
        "content-type": "application/json",
        "remote-user": "alice",
        "x-forwarded-for": "198.51.100.7",
    }
    connection.request("POST", "/login/sample-headers/verify", "{}", headers)
    status = connection.getresponse().status
    connection.close()
    return status


@pytest.fixture
def behind_a_proxy() -> Iterator[tuple[ServerProcess, str]]:
    """A real server with a loopback listener and a unix socket a proxy would use."""
    directory = tempfile.mkdtemp(prefix="actl-px-", dir="/tmp")  # socket paths are short
    path = f"{directory}/proxy.sock"
    paths = Paths.from_env()
    paths.ensure()
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    (paths.config_dir / "config.toml").write_text(
        "[web]\n"
        'public_url = "https://agents.example.com"\n'
        "[[web.listen]]\n"
        'address = "127.0.0.1:8790"\n'
        "[[web.listen]]\n"
        f'address = "unix:{path}"\n'
        'trust = "proxy"\n'
        'identity_headers = ["remote-user"]\n'
    )
    identities = Identities(paths)
    identities.add("sample-sso", SUBJECT, by="cli")  # what lets a public server start
    identities.add("sample-headers", "alice", by="cli")
    try:
        with ServerProcess(env=_with_the_sample()) as server:
            yield server, path
    finally:
        shutil.rmtree(directory)


def test_proxy_headers_count_only_from_the_proxy(behind_a_proxy) -> None:
    server, path = behind_a_proxy
    proxied = _post(_UnixConnection(path), "agents.example.com", "https://agents.example.com")
    assert proxied == 200, server.logs
    direct = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    assert _post(direct, f"127.0.0.1:{server.port}", f"http://127.0.0.1:{server.port}") == 403
