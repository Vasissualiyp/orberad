"""`actl doctor`: the exposure line, and `--exposure` in detail."""

from __future__ import annotations

import io
import json
import os
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from agentctl_core.auth.contrib import Auth
from agentctl_core.auth.exposure import TAILNET_SUFFIX, TAILNET_V4, Enrolled
from agentctl_core.auth.login import LoginService
from agentctl_core.cli import doctor, exposure, main
from agentctl_core.cli.contrib import Commands
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths

URL = "https://agents.example.com"
TS = str(TAILNET_V4[7])


@pytest.fixture(autouse=True)
def nothing_enrolled(monkeypatch) -> list[Enrolled]:
    found = [Enrolled()]
    monkeypatch.setattr(LoginService, "enrolled", lambda self: found[0])
    return found


def booted(**web: Any) -> Booted:
    contributors = [CorePoints(), Harnesses(), Auth(), Commands()]
    return boot(contributors, paths=Paths.from_env(), config=Config({"web": web}))


def run(found: Booted, *argv: str) -> tuple[int, str]:
    out = io.StringIO()
    return main.run(["doctor", *argv], found, out, io.StringIO()), out.getvalue()


def by_id(found: Booted) -> dict[str, list[doctor.Check]]:
    result: dict[str, list[doctor.Check]] = {}
    for check in exposure.checks(found):
        result.setdefault(check.id, []).append(check)
    return result


def test_the_summary_line() -> None:
    assert exposure.summary(booted()) == doctor.Check("exposure", "ok", "local: may start")
    check = exposure.summary(booted(public_url=URL))
    assert (check.status, check.detail) == ("fail", "public: No sign-in method fits the internet.")
    assert "actl web login add password --totp" in check.fix and "\n" not in check.fix
    check = exposure.summary(booted(listen=[{"address": "box1:1"}]))
    assert check.status == "fail" and "name cannot be listened on" in check.detail


def test_the_summary_counts_what_is_enrolled(nothing_enrolled) -> None:
    Paths.from_env().ensure()
    nothing_enrolled[0] = Enrolled(password=True, totp=True)
    assert exposure.summary(booted(public_url=URL)).status == "ok"


def test_a_healthy_server_in_detail_and_nothing_is_made() -> None:
    status, text = run(booted(), "--exposure")
    assert status == 0, text
    assert [line.split()[1] for line in text.splitlines()] == [
        "listen",
        "url",
        "class",
        "methods",
        "start",
    ]
    assert "127.0.0.1:8790: class local, trust none, no TLS" in text
    assert "public_url is not set" in text and "0 passkeys, password none" in text
    status, text = run(booted(), "--exposure", "--json")
    data = json.loads(text)
    assert data["ok"] is True and set(data) == {"ok", "checks"}
    assert not Paths.from_env().state_dir.exists()


def test_every_problem_is_listed_and_fails() -> None:
    found = booted(listen=[{"address": "0.0.0.0:1"}], public_url="http://agents.example.com")
    status, text = run(found, "--exposure")
    assert status == 1
    assert len(by_id(found)["start"]) == 3  # plain HTTP, the URL, no method
    assert text.count("fix: ") == 3
    status, text = run(booted(listen=[{"address": "x:1"}]), "--exposure")
    assert status == 1 and "fail  start" in text


def test_methods_are_counted(nothing_enrolled) -> None:
    Paths.from_env().ensure()
    nothing_enrolled[0] = Enrolled(("a.b", "c.d"), True, False, 1, 2, 3)
    (check,) = by_id(booted())["methods"]
    assert check.detail == (
        "2 passkeys, password without code, 1 identities, 2 single sign-on, 3 paired devices"
    )


def test_methods_that_cannot_be_counted(monkeypatch) -> None:
    Paths.from_env().ensure()

    def broken(self) -> Enrolled:
        raise RuntimeError("no")

    monkeypatch.setattr(LoginService, "enrolled", broken)
    (check,) = by_id(booted())["methods"]
    assert check.status == "warn"
    assert exposure.summary(booted(public_url=URL)).status == "fail"


def test_hosts_that_were_refused_are_named() -> None:
    paths = Paths.from_env()
    paths.ensure()
    rows = [{"host": "evil.example.com\x1b[31m", "at": "x"}] * 2 + [{"host": "b.example.com"}]
    (paths.state_dir / "web.json").write_text(json.dumps({"v": 1, "bad_hosts": rows}))
    found = by_id(booted())["host"]
    assert [c.status for c in found] == ["warn", "warn"]
    assert "add it as web.public_url if it is yours" in found[0].detail
    status, text = run(booted(), "--exposure")
    assert status == 0 and "\x1b" not in text


@pytest.mark.parametrize("content", ["junk", '{"v": 1, "bad_hosts": "x"}'])
def test_a_broken_state_file_is_not_fatal(content: str) -> None:
    paths = Paths.from_env()
    paths.ensure()
    (paths.state_dir / "web.json").write_text(content)
    assert "host" not in by_id(booted())


def test_the_unix_socket_and_its_directory(tmp_path: Path) -> None:
    directory = tmp_path / "run"
    directory.mkdir(mode=0o700)
    path = directory / "p.sock"
    web = {"listen": [{"address": f"unix:{path}", "trust": "proxy"}], "public_url": URL}
    (check,) = by_id(booted(**web))["socket"]
    assert check.status == "ok" and "made at the start" in check.detail
    path.touch()
    path.chmod(0o600)
    assert "mode 600" in by_id(booted(**web))["socket"][0].detail
    path.chmod(0o666)
    assert by_id(booted(**web))["socket"][0].status == "fail"
    directory.chmod(0o777)
    assert "not writable" in by_id(booted(**web))["socket"][0].detail


def test_the_proxy_secret(tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    entry = {
        "address": "127.0.0.1:1",
        "trust": "proxy",
        "proxy_peers": ["127.0.0.1"],
        "proxy_secret_file": str(secret),
    }
    (check,) = by_id(booted(listen=[entry], public_url=URL))["proxy"]
    assert check.status == "fail"
    secret.write_text("s" * 40)
    secret.chmod(0o600)
    (check,) = by_id(booted(listen=[entry], public_url=URL))["proxy"]
    assert check.status == "ok" and "40 bytes" in check.detail and "sss" not in check.detail


NAME = f"box1.example-tailnet.{TAILNET_SUFFIX}"


@pytest.mark.parametrize(
    ("answer", "status", "said"),
    [
        (f'{{"CertDomains": ["{NAME}"]}}', "ok", "works"),
        ('{"CertDomains": []}', "warn", "no certificate"),
        (None, "warn", "failed"),
    ],
)
def test_the_tailscale_line(monkeypatch, answer, status: str, said: str) -> None:
    class Client:
        def __init__(self, config) -> None:
            pass

        def status(self) -> dict:
            if answer is None:
                raise OSError("no daemon")
            return json.loads(answer)

    monkeypatch.setattr(exposure, "Tailscale", Client)
    web = {"listen": [{"address": "unix:/s", "trust": "tailscale"}]}
    (check,) = by_id(booted(public_url=f"https://{NAME}", **web))["tailscale"]
    assert check.status == status and said in check.detail


class Answer(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(401)
        self.send_header("content-length", "0")
        self.end_headers()

    def log_message(self, *args: Any) -> None:
        pass


def test_a_running_server_with_its_own_tls_is_probed(tmp_path: Path) -> None:
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "agents.example.com")])
    now = datetime.datetime.now(datetime.UTC)
    builder = x509.CertificateBuilder().subject_name(name).issuer_name(name)
    builder = builder.public_key(key.public_key()).serial_number(1)
    builder = builder.not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
    pem = serialization.Encoding.PEM
    (tmp_path / "c.pem").write_bytes(builder.sign(key, hashes.SHA256()).public_bytes(pem))
    (tmp_path / "k.pem").write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "c.pem", tmp_path / "k.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"https://127.0.0.1:{server.server_address[1]}/"
        check = doctor._probe([url], os.getpid())
    finally:
        server.shutdown()
        server.server_close()
    assert check.status == "ok", check.detail


def test_tls_files_that_do_not_work_fail_the_start(tmp_path: Path, nothing_enrolled) -> None:
    nothing_enrolled[0] = Enrolled(owner_devices=1)
    Paths.from_env().ensure()
    (tmp_path / "c.pem").write_text("not a certificate")
    listen = {"address": "192.0.2.10:1", "tls_cert": str(tmp_path / "c.pem")}
    for key in (tmp_path / "missing.pem", tmp_path / "c.pem"):
        found = booted(listen=[{**listen, "tls_key": str(key)}])
        check = exposure.summary(found)
        assert check.status == "fail" and "192.0.2.10:1" in check.detail, check
        (start,) = by_id(found)["start"]
        assert start.status == "fail" and "tls_cert" in start.fix


def test_a_fix_of_several_lines_is_printed_line_under_line() -> None:
    status, text = run(booted(public_url=URL), "--exposure")
    assert status == 1
    lines = text.splitlines()
    at = next(i for i, line in enumerate(lines) if "fix: run in this terminal:" in line)
    start = lines[at].index("run in this terminal:")
    assert lines[at].endswith("actl web login add password --totp")
    assert lines[at + 1][:start].strip() == ""
    assert lines[at + 1][start:].startswith("or add a passkey:")
