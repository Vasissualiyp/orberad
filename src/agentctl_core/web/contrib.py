"""The web surface's built-in contributor: the `web` command, its settings and the device sweep."""

from __future__ import annotations

from typing import Any

from agentctl_core.agents import rails
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.kernel.contrib import CliCommand, SettingsSchema, Worker
from agentctl_core.model.types import Actor

SWEEP_EVERY = 600.0


def _number(kind: str, default: int, low: int, high: int) -> dict[str, Any]:
    bounds = {"minimum": low, "maximum": high}
    return {"type": kind, "default": default, **bounds, "x-restart": True}


SETTINGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "web.port": _number("integer", 8790, 1, 65535),
        "web.threads": _number("integer", 16, 1, 256),
        "web.body_timeout_s": _number("number", 30, 1, 600),
        "web.header_timeout_s": _number("number", 10, 1, 600),
        "web.sse_keepalive_s": _number("number", 15, 1, 600),
    },
}


class WebCore:
    id = "core.web"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    #: The device sessions of this process. The server uses this very object, so that the sweep
    #: knows which devices it served lately.
    sessions: SessionStore

    def register(self, api: Any) -> None:
        self.sessions = SessionStore(
            api.paths, config=api.settings, clock=api.clock, journal=api.journal()
        )
        api.points.contribute(
            "core.cli",
            CliCommand("web", "web server, pairing and devices", "agentctl_core.web.cmd:command"),
        )
        api.points.contribute(
            "core.workers", Worker("device-sweep", self._sweep, every=SWEEP_EVERY)
        )
        # (owner, scope) names a schema, and "core" has one already: the web server's own
        # settings are listed under "web".
        api.points.contribute("core.settings", SettingsSchema("web", "server", SETTINGS))
        api.on_ready(self._ready)

    def _ready(self, booted: Any) -> None:
        self._booted = booted

    def persons_provider(self, owner: str, channel: str, surface: str) -> Any:
        """`api.person_channel` of a plugin."""
        from agentctl_core.web.persons import handle

        return handle(self._booted, owner, channel, surface)

    def audit_writer(
        self, api: Any, surface: str, action: str, target: str | None, outcome: str
    ) -> None:
        """`api.audit` of a plugin. In a command line the actor is who runs it (an agent is told
        apart from a person), anywhere else the plugin itself; never what the plugin says."""
        actor = api.actor
        if surface == "cli":
            actor = rails.cli_actor()
            if actor.agent is not None:
                actor = Actor("agent", agent=actor.agent)
        Audit(api.paths, clock=api.clock).write(action, result=outcome, actor=actor, target=target)

    def _sweep(self, stop: Any) -> None:
        self.sessions.sweep()
