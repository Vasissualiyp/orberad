"""Contributor of the HTTP API: every /api, /login and /about route and the stream workers."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import Policy, Route, Worker
from agentctl_core.kernel.lazy import lazy
from agentctl_core.web.routes import account, notify, plugins
from agentctl_core.web.tail import Live

UPLOAD_MAX = 100 * 1024 * 1024


def _get(path: str, target: str, role: str = "viewer", **policy: Any) -> Route:
    policy = {"body": "none", **policy}
    handler = lazy(f"agentctl_core.web.routes.{target}")
    return Route("GET", path, handler, Policy(role=role, **policy))


def _post(path: str, target: str, role: str = "owner", **policy: Any) -> Route:
    handler = lazy(f"agentctl_core.web.routes.{target}")
    return Route("POST", path, handler, Policy(role=role, **policy))


def _past() -> list[Route]:
    """The history and the saved workspaces."""
    return [
        _get("/api/history", "history:get"),
        _get("/api/history/lanes", "history:lanes"),
        _get("/api/history/turn", "history:turn", rate="grep"),
        _get("/api/workspaces", "workspaces:get"),
        _post("/api/workspaces", "workspaces:order", rate="layout", own_rate=True),
        _post("/api/workspaces/{id}", "workspaces:save", rate="layout", own_rate=True),
        _post(
            "/api/workspaces/{id}/delete",
            "workspaces:delete",
            rate="layout",
            own_rate=True,
            audit="workspace.delete",
        ),
    ]


def _agents() -> list[Route]:
    """One agent's view, actions and files, and the searches over all of them."""
    agent = "/api/agents/{ref}"
    return [
        _get(agent, "agents:view"),
        _get(f"{agent}/transcript", "agents:transcript"),
        _get(f"{agent}/tool", "agents:tool"),
        _get(f"{agent}/screen", "agents:screen"),
        _post(f"{agent}/send", "agents:send", audit="agent.send"),
        _post(f"{agent}/answer", "agents:answer", human=True, rate="answer", audit="agent.answer"),
        _post(f"{agent}/kill", "agents:kill", human=True, rate="kill", audit="agent.kill"),
        _post(f"{agent}/mark", "agents:mark", rate="control"),
        _post(f"{agent}/seen", "agents:seen", rate="seen", own_rate=True),
        _post(f"{agent}/pin", "agents:pin", rate="control"),
        _post(f"{agent}/label", "agents:label", rate="control"),
        _post(f"{agent}/name", "agents:name", rate="control"),
        _post(f"{agent}/dismiss", "agents:dismiss"),
        _post(f"{agent}/undismiss", "agents:undismiss"),
        _post(f"{agent}/model", "agents:model", rate="control", audit="agent.model"),
        _get(f"{agent}/handoff", "lifecycle:preview", "owner"),
        _post(
            f"{agent}/handoff",
            "lifecycle:handoff",
            human=True,
            rate="start",
            audit="agent.handoff",
        ),
        _post(
            f"{agent}/duplicate",
            "lifecycle:duplicate",
            human=True,
            rate="start",
            audit="agent.duplicate",
        ),
        _post(
            f"{agent}/revive", "lifecycle:revive", human=True, rate="start", audit="agent.revive"
        ),
        # a person's deletions have no rate category of their own
        _post(f"{agent}/delete", "lifecycle:delete", human=True, audit="agent.delete"),
        _post(
            "/api/agents/delete-dead",
            "lifecycle:delete_dead",
            human=True,
            audit="agent.delete_dead",
        ),
        _get("/api/search", "lifecycle:search", rate="grep"),
        _get("/api/sessions", "lifecycle:sessions", "owner"),
        _post(
            f"{agent}/upload",
            "agents:upload",
            rate="upload",
            audit="agent.upload",
            body="stream",
            max_body=UPLOAD_MAX,
        ),
        _get(f"{agent}/outbox", "agents:outbox"),
        _get(f"{agent}/outbox/{{name}}", "agents:outbox_file", rate="outbox", audit="agent.outbox"),
    ]


def routes() -> list[Route]:
    """A POST also counts against the general `post` rate, and `rate` comes on top.

    With `own_rate` only `rate` counts: the page sends these by itself.
    """
    return [
        *account.routes(),
        *notify.routes(),
        *plugins.routes(),
        _post("/login/pair", "login:pair", "public", rate="pair"),
        _post("/login/{provider}/begin", "login:begin", "public", rate="authfail", max_body=65536),
        _post(
            "/login/{provider}/verify", "login:verify", "public", rate="authfail", max_body=65536
        ),
        _get("/api/session", "session:get"),
        _post("/api/session/logout", "session:logout", "viewer"),
        _get("/about/licence", "about:licence", "public"),
        _get("/about/source.tar.gz", "about:source"),
        _get("/api/fleet", "fleet:fleet"),
        _get("/api/events", "fleet:events", stream=True),
        _post("/api/watch", "fleet:watch", "viewer", rate="watch", own_rate=True),
        _post("/api/continue", "fleet:continue_limited", rate="control"),
        *_agents(),
        _post("/api/new", "new:start", rate="start", audit="agent.start"),
        _get("/api/new/choices", "new:choices", "owner"),
        _get("/api/new/complete", "new:complete", "owner"),
        _get("/api/models", "new:models"),
        _get("/api/hosts", "hosts:get"),
        _get("/api/groups", "groups:get"),
        # every other operation than `layout` also counts against post and group: see the handler
        _post("/api/groups", "groups:change", rate="layout", own_rate=True),
        *_past(),
        _get("/api/settings/schema", "settings:schema"),
        _get("/api/settings", "settings:get"),
        _post("/api/settings", "settings:save", rate="settings", audit="settings"),
        _post(
            "/api/pair",
            "pair:create",
            human=True,
            rate="pairmake",
            audit="pair.create",
            step_up=True,
        ),
        _get("/api/channels", "channels:get", "owner"),
        _post(
            "/api/channels/{id}/code",
            "channels:code",
            human=True,
            rate="pairmake",
            audit="channel.code",
            step_up=True,
        ),
        _get("/api/devices", "devices:get", "owner"),
        _post(
            "/api/devices/revoke",
            "devices:revoke_many",
            human=True,
            rate="control",
            audit="device.revoke",
        ),
        _post("/api/devices/{id}/revoke", "devices:revoke", rate="control", audit="device.revoke"),
    ]


class ApiRoutes:
    id = "core.api"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        for route in routes():
            api.points.contribute("core.routes", route)
        live = Live(api.paths, api.bus, api.clock)
        api.services.provide("core.live", live, version="1.0")
        workers = (
            Worker("journal-tail", live.tail),
            Worker("sse-reconcile", live.reconcile, every=5.0, when="watched"),
            Worker("turns-poll", live.turns, every=1.0, when="watched"),
        )
        for worker in workers:
            api.points.contribute("core.workers", worker)
