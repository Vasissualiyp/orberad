"""Findings of the independent security review in the plugin routes; each test fails without
its fix. The fixtures are those of test_plugins_routes."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from tests.unit.web.test_plugins_routes import URL, Env, env, finished, post, remotes, server

from agentctl_core.plugins import gitsafe

__all__ = ["env", "remotes", "server"]  # fixtures


@pytest.mark.parametrize(
    "url", ["https://tok3n@example.com/x.git", "https://u:hunter2@example.com/x"]
)
def test_a_refused_fetch_keeps_no_credentials_in_the_audit(server, env: Env, url: str) -> None:
    """The audit line of a request refused before its handler (here: no fresh proof) is written
    from the body as it came, once the body was read for the mark of a click."""
    http = server.session(fresh=False)
    reply = http.post("/api/plugins/fetch", {"url": url, "via": "click"})  # the mark in the body
    assert reply.json()["code"] == "step_up"
    kept = (env.paths.auth_dir / "audit.jsonl").read_text()
    assert "plugins.fetch" in kept
    assert "tok3n" not in kept and "hunter2" not in kept


def test_a_slow_fetch_does_not_stop_a_plugin_being_switched_off(
    server, env: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A fetch only reads a stranger's server, for up to 120 s; switching off a plugin that
    misbehaves must not wait for it."""
    env.installed("demo")
    env.publish("other")
    real, gate, started = gitsafe.fetch, threading.Event(), threading.Event()

    def slow(repo: Path, source: gitsafe.Source) -> str:
        started.set()
        assert gate.wait(20)
        return real(repo, source)

    monkeypatch.setattr(gitsafe, "fetch", slow)
    http = server.session()
    job = post(http, "/api/plugins/fetch", {"url": URL.format("other")})
    try:
        assert started.wait(20)
        reply = post(http, "/api/plugins/demo/disable")
        assert reply.status == 200, reply.json()
        assert reply.json()["changed"] == ["demo"]
        busy = post(http, "/api/plugins/fetch", {"url": URL.format("demo")})
        assert (busy.status, busy.json()["code"]) == (409, "busy")
    finally:
        gate.set()
    assert finished(http, job)["state"] == "done"
