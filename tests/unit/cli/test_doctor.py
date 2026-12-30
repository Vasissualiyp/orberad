"""`actl doctor` against a made-up installation."""

from __future__ import annotations

import io
import json
import os
import stat
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest

from agentctl_core.agents import rails
from agentctl_core.auth.contrib import SESSION_SETTINGS, Auth
from agentctl_core.auth.ratelimit import BASE_LIMITS
from agentctl_core.cli import doctor, main
from agentctl_core.cli.contrib import COMMANDS, Commands
from agentctl_core.harness import registry
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths
from agentctl_core.tmux import server as tmux


class Failing:
    id = owner = "sample-x"

    def register(self, api: Any) -> None:
        raise RuntimeError("cannot start")


class Needy:
    id = owner = "sample-y"
    requires = ("sample-x",)

    def register(self, api: Any) -> None:
        pass


def script(path: Path, body: str) -> Path:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o700)
    return path


@pytest.fixture(autouse=True)
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A tmux, a claude and a socket directory of the test's own."""
    binaries = tmp_path / "bin"
    binaries.mkdir()
    monkeypatch.setenv("ACTL_TMUX_BIN", str(script(binaries / "tmux", "echo tmux 3.4")))
    script(binaries / "claude", "exit 1")
    monkeypatch.setenv("PATH", f"{binaries}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(tmux, "socket_root", lambda: tmp_path / "sockets")
    monkeypatch.setattr(rails, "relay_state", lambda: "none")  # not the tests' own sandbox
    return binaries


def booted(*extra: Any, config: dict | None = None, disabled: tuple[str, ...] = ()) -> Booted:
    contributors = [CorePoints(), Harnesses(), Auth(), Commands(), *extra]
    return boot(contributors, paths=Paths.from_env(), config=Config(config), disabled=disabled)


def checks(found: Booted) -> dict[str, list[doctor.Check]]:
    by_id: dict[str, list[doctor.Check]] = {}
    for check in doctor.run_checks(found):
        by_id.setdefault(check.id, []).append(check)
    return by_id


def only(found: Booted, ident: str) -> doctor.Check:
    (check,) = checks(found)[ident]
    return check


def run(found: Booted, *argv: str) -> tuple[int, str]:
    out = io.StringIO()
    return main.run(["doctor", *argv], found, out, io.StringIO()), out.getvalue()


def test_a_healthy_installation(tmp_path: Path) -> None:
    status, text = run(booted())
    assert status == 0, text
    assert not [line for line in text.splitlines() if line.startswith(("warn", "fail"))]
    status, text = run(booted(), "--json")
    data = json.loads(text)
    assert data["ok"] is True and {c["status"] for c in data["checks"]} == {"ok"}
    assert [e["id"] for e in data["boot"]][-1] == "core.cli"
    assert not (tmp_path / "sockets").exists() and not Paths.from_env().state_dir.exists()


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ("echo tmux 3.2a", "ok"),
        ("echo tmux next-3.5", "ok"),
        ("echo tmux 3.1c", "fail"),
        ("echo tmux 2.9", "fail"),
        ("echo tmux master", "warn"),
        ("exit 1", "fail"),
    ],
)
def test_tmux_versions(machine: Path, body: str, status: str) -> None:
    script(machine / "tmux", body)
    assert only(booted(), "tmux").status == status


def test_missing_tmux_fails_and_missing_claude_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTL_TMUX_BIN", "/nonexistent/tmux")
    found = booted(config={"harness": {"claude": {"command": ["no-such-claude-x"]}}})
    assert only(found, "tmux").status == "fail"
    assert only(found, "claude").status == "warn"
    status, text = run(found)
    assert status == 1 and "fix: " in text and "ACTL_TMUX_BIN" in text


def test_a_failed_and_a_skipped_plugin_are_listed() -> None:
    status, text = run(booted(Failing(), Needy()))
    assert status == 1
    assert "sample-x: failed, cannot start" in text
    assert "sample-y: skipped, requires sample-x, which failed" in text


def test_a_disabled_plugin_is_not_a_fault() -> None:
    found = booted(Failing(), Needy(), disabled=("sample-x",))
    by_id = {c.detail.split(":")[0]: c for c in checks(found)["boot"]}
    assert by_id["sample-x"].status == "ok" and "disabled in config" in by_id["sample-x"].detail
    assert by_id["sample-y"].status == "warn" and "disabled" in by_id["sample-y"].detail
    assert run(found)[0] == 0


def test_the_socket_directory(tmp_path: Path) -> None:
    directory = tmp_path / "sockets"
    assert only(booted(), "socket").status == "ok"  # not made yet
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    assert only(booted(), "socket").status == "ok"
    directory.chmod(0o750)
    assert only(booted(), "socket").status == "fail"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o750  # looked at, not repaired
    directory.rmdir()
    directory.symlink_to(tmp_path)
    assert only(booted(), "socket").status == "fail"


def test_a_configured_socket(tmp_path: Path) -> None:
    good = booted(config={"tmux": {"socket": str(tmp_path / "s.sock")}})
    assert only(good, "socket").status == "ok"
    for bad in ("relative.sock", str(tmp_path / "missing" / "s.sock"), "/" + "x" * 200):
        assert only(booted(config={"tmux": {"socket": bad}}), "socket").status == "fail"


def test_state_that_others_can_read_fails() -> None:
    paths = Paths.from_env()
    paths.ensure()
    secret = paths.auth_dir / "devices.json"
    secret.write_text("{}")
    secret.chmod(0o600)
    assert only(booted(), "state").status == "ok"
    secret.chmod(0o644)
    check = only(booted(), "state")
    assert check.status == "fail" and "devices.json" in check.detail
    assert stat.S_IMODE(secret.stat().st_mode) == 0o644


@pytest.mark.parametrize(
    ("address", "status"),
    [
        ("127.0.0.1:8790", "ok"),
        ("localhost:1", "ok"),
        ("[::1]:8790", "ok"),
        ("unix:/tmp/x.sock", "ok"),
        ("0.0.0.0:8790", "fail"),
        ("192.0.2.7:8790", "fail"),
        ("box1:8790", "fail"),
    ],
)
def test_exposure(address: str, status: str) -> None:
    found = booted(config={"web": {"listen": [{"address": address}]}})
    assert only(found, "exposure").status == status


class Answer(BaseHTTPRequestHandler):
    status = 401
    seen: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        self.seen.append(self.path)
        self.send_response(self.status)
        self.send_header("content-length", "0")
        self.end_headers()

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    http = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    Answer.status, Answer.seen = 401, []
    yield f"http://127.0.0.1:{http.server_port}/"
    http.shutdown()
    http.server_close()
    thread.join()


def web_json(**fields: Any) -> None:
    paths = Paths.from_env()
    paths.ensure()
    path = paths.state_dir / "web.json"
    path.write_text(json.dumps({"v": 1, "rev": 1, "pid": os.getpid(), **fields}))
    path.chmod(0o600)


def test_no_server_running() -> None:
    assert only(booted(), "server").detail == "not running"


def test_a_running_server_answers_401(server: str) -> None:
    web_json(
        urls=[server],
        boot=[{"id": "p", "owner": "p", "status": "failed", "reason": "boom"}],
        workers=[
            {"id": "w1", "state": "waiting", "last_error": None},
            {"id": "w2", "state": "waiting", "last_error": "bang"},
        ],
    )
    by_id = checks(booted())
    in_server, failed = by_id["server"]
    assert in_server.status == "ok" and server in in_server.detail
    assert Answer.seen == ["/api/session"]
    assert failed.status == "fail" and "boom" in failed.detail
    assert [c.status for c in by_id["worker"]] == ["ok", "warn"]


def test_a_server_that_answers_otherwise_fails(server: str) -> None:
    Answer.status = 200
    web_json(urls=[server])
    assert only(booted(), "server").status == "fail"


def test_a_proxy_setting_does_not_move_the_probe(
    server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("http_proxy", "http://192.0.2.1:9")
    web_json(urls=[server])
    assert only(booted(), "server").status == "ok"


@pytest.mark.parametrize(
    "urls", [["http://192.0.2.9:8790/"], ["http://example.com/"], ["http://127.0.0.1:x/"], [], None]
)
def test_only_a_loopback_url_is_asked(urls: Any) -> None:
    web_json(urls=urls)
    assert only(booted(), "server").status == "warn"


def test_a_server_that_does_not_answer_fails(server: str) -> None:
    web_json(urls=["http://127.0.0.1:9/"])
    assert only(booted(), "server").status == "fail"


def test_a_leftover_web_json_warns() -> None:
    gone = os.fork()
    if gone == 0:
        os._exit(0)
    os.waitpid(gone, 0)
    web_json(pid=gone, urls=["http://127.0.0.1:9/"])
    check = only(booted(), "server")
    assert check.status == "warn" and "left from" in check.detail


def test_an_unreadable_web_json_warns() -> None:
    web_json(v=99)
    assert only(booted(), "server").status == "warn"


# --- the built-in contributors of this part -------------------------------------------------


def test_what_the_built_ins_contribute() -> None:
    found = booted()
    harnesses = found.points.items("core.harnesses")
    assert list(harnesses) == [registry.get(k) for k in ("claude", "fake", "codex", "opencode")]
    limits = {c.name: c.per_minute for c in found.points.items("core.rate_limits")}
    assert limits == dict(BASE_LIMITS)
    (settings,) = found.points.items("core.settings")
    assert (settings.owner, settings.scope) == ("core", "server")
    properties = settings.schema["properties"]
    assert set(properties) == set(SESSION_SETTINGS)
    assert [p["default"] for p in properties.values()] == [7.0, 90.0, 600.0]
    assert [c.name for c in found.points.items("core.cli")] == [
        *(name for name, _ in COMMANDS),
    ]  # fmt: skip
