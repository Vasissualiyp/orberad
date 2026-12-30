"""Plugins over HTTP: the list, the changes a person asks for, and the jobs they become.

Every change needs an owner who is a person. What brings or changes code also needs a fresh proof
that it is them. The work is done by the service `core.plugins` (plugins/manager.py).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.kernel.errors import NotFound, Refused, ServiceMissing
from agentctl_core.kernel.lazy import lazy
from agentctl_core.web.http import Request, Response

# The route table imports this module in every command: what only a request needs comes later.


def _field(req: Request, name: str, kind: type = str, *, required: bool = True) -> Any:
    from agentctl_core.web.routes.session import field

    return field(req, name, kind, required=required)


def _bad(message: str) -> Exception:
    from agentctl_core.web.routes.session import bad

    return bad(message)


def routes() -> list[Route]:
    def get(path: str, name: str, role: str = "viewer") -> Route:
        handler = lazy(f"agentctl_core.web.routes.plugins:{name}")
        return Route("GET", path, handler, Policy(role=role, body="none"))

    def post(path: str, name: str, *, audited: bool = True, **policy: Any) -> Route:
        handler = lazy(f"agentctl_core.web.routes.plugins:{name}")
        audit = f"plugins.{name}" if audited else None
        return Route("POST", path, handler, Policy(human=True, audit=audit, **policy))

    one = "/api/plugins/{id}"
    return [
        get("/api/plugins", "overview"),
        get(one, "info"),
        get("/api/plugins/jobs/{job}", "job", "owner"),
        post(f"{one}/enable", "enable", rate="settings"),
        post(f"{one}/disable", "disable", rate="settings"),
        post(f"{one}/remove", "remove", rate="settings"),
        post("/api/plugins/fetch", "fetch", rate="settings", step_up=True),
        post("/api/plugins/install", "install", step_up=True),
        post(f"{one}/check-update", "check_update", rate="settings", audited=False),
        post(f"{one}/update", "update", step_up=True),
        post(f"{one}/rollback", "rollback", step_up=True),
        post("/api/plugins/restart", "restart"),
        post("/api/plugins/hosts", "hosts", audited=False),
        post("/api/plugins/sync", "sync", rate="settings", step_up=True),
        post("/api/plugins/indexes", "indexes", rate="settings", audited=False),
    ]


def _service(req: Request) -> Any:
    try:
        return req.app.services.require("core.plugins", ">=1,<2")
    except ServiceMissing:
        raise Refused("planned", "this server has no plugin service") from None


def _person(req: Request) -> Any:
    """The service, for a person only: the pipeline has checked owner and click already."""
    actor = req.actor
    if actor.agent is not None or not actor.human or actor.surface.startswith("plugin:"):
        raise Refused("human_only", "only a person can change plugins")
    return _service(req)


def _owner(req: Request) -> bool:
    return req.actor.role == "owner"


def _id(req: Request) -> str:
    from agentctl_core.plugins import manifest

    plugin_id = req.params["id"]
    if not manifest.ID_RE.match(plugin_id):
        raise NotFound("no such plugin")
    return plugin_id


def _flag(req: Request, name: str) -> bool:
    return _field(req, name, bool, required=False) is True


def _only(req: Request, *names: str) -> None:
    """A request that says more than it may is refused: a notice or a URL never comes back."""
    body = req.json if isinstance(req.json, Mapping) else {}
    if body.keys() - {*names, "via"}:
        raise _bad(f"only {', '.join(names) or 'nothing'} may be sent")


def overview(req: Request) -> Response:
    manager = _service(req)
    return Response.json(manager.overview(owner=_owner(req), report=req.app.report))


def info(req: Request) -> Response:
    manager = _service(req)
    return Response.json(manager.info(_id(req), owner=_owner(req), report=req.app.report))


def job(req: Request) -> Response:
    return Response.json(_service(req).job(req.params["job"]))


def enable(req: Request) -> Response:
    manager, plugin_id = _person(req), _id(req)
    # What was installed from git was agreed to; a directory's content may have changed since.
    if manager.needs_proof(plugin_id):
        from agentctl_core.web.pipeline.stepup import demand
        from agentctl_core.web.pipeline.trust import login_context

        refused = demand(req.app, req.device, login_context(req))
        if refused is not None:
            return refused
    done = manager.enable(plugin_id, force=_flag(req, "force"), cascade=_flag(req, "cascade"))
    return Response.json(done)


def disable(req: Request) -> Response:
    done = _person(req).disable(_id(req), cascade=_flag(req, "cascade"))
    return Response.json(done)


def remove(req: Request) -> Response:
    done = _person(req).remove(_id(req), purge=_flag(req, "purge"), cascade=_flag(req, "cascade"))
    return Response.json(done)


def fetch(req: Request) -> Response:
    from agentctl_core.plugins import gitsafe

    url = _field(req, "url", required=False)
    if url is not None:
        # The audit line is written from this body: a password in a refused URL stays out of it.
        req.json["url"] = gitsafe.redact_url(url)
    manager = _person(req)
    _only(req, "url", "ref", "index_id")
    index_id = _field(req, "index_id", required=False)
    if (url is None) == (index_id is None):
        raise _bad("give url or index_id")
    args = {"url": url, "index_id": index_id, "ref": _field(req, "ref", required=False)}
    return Response.json(manager.start("fetch", args))


def install(req: Request) -> Response:
    manager = _person(req)
    _only(req, "notice_id")
    return Response.json(manager.start("install", {"notice_id": _field(req, "notice_id")}))


def check_update(req: Request) -> Response:
    manager = _person(req)
    _only(req, "ref")
    args = {"id": _id(req), "ref": _field(req, "ref", required=False)}
    return Response.json(manager.start("check_update", args))


def update(req: Request) -> Response:
    manager = _person(req)
    _only(req, "notice_id")
    args = {"id": _id(req), "notice_id": _field(req, "notice_id")}
    return Response.json(manager.start("update", args))


def rollback(req: Request) -> Response:
    manager = _person(req)
    _only(req, "commit")
    args = {"id": _id(req), "commit": _field(req, "commit", required=False)}
    return Response.json(manager.start("rollback", args))


def restart(req: Request) -> Response:
    return Response.json(_person(req).start("restart", {}))


def hosts(req: Request) -> Response:
    return Response.json(_person(req).start("hosts", {}))


def sync(req: Request) -> Response:
    """Installs the Python packages of the enabled plugins: code from outside, so step-up."""
    manager = _person(req)
    _only(req)
    return Response.json(manager.start("sync", {}))


def indexes(req: Request) -> Response:
    manager = _person(req)
    _only(req)
    return Response.json(manager.start("indexes", {}))
