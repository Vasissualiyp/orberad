"""Saved workspaces."""

from __future__ import annotations

from collections.abc import Mapping

from agentctl_core.web.http import HttpError, Request, Response
from agentctl_core.web.routes.session import bad, field
from agentctl_core.workspaces import hub, tree


def _only(req: Request, *names: str) -> None:
    extra = sorted(set(req.json) - set(names)) if isinstance(req.json, Mapping) else []
    if extra:
        raise bad(f"unknown field {extra[0][:40]}")


def _ident(req: Request) -> str:
    ident = req.params["id"]
    if ident in tree.RESERVED:
        raise HttpError(404, "not_found", "not found")
    return ident


def get(req: Request) -> Response:
    found = req.app.backend.workspaces()
    return Response.json({"workspaces": found, "stale": hub.stale()})


def save(req: Request) -> Response:
    ident = _ident(req)
    _only(req, "name", "root", "expect_rev")
    name, root = field(req, "name"), field(req, "root", dict)
    expect = field(req, "expect_rev", int, required=False)

    def note(result: str, rev: int | None, code: str | None = None) -> None:
        req.app.audit.write(
            "workspace.save",
            result=result,
            actor=req.actor,
            device_name=req.device.name if req.device else None,
            address=req.client,
            target=ident,
            args={"id": ident, "rev": rev, "panels": tree.count(root)},
            code=code,
        )

    try:
        saved = req.app.backend.workspace_save(ident, name, root, expect, req.actor)
    except Exception as error:
        note("error", expect, getattr(error, "code", None))
        raise
    note("ok", saved.rev)
    return Response.json(saved)


def order(req: Request) -> Response:
    _only(req, "order")
    ids = field(req, "order", list)
    if not 0 < len(ids) <= tree.LIMITS["workspaces"] or not all(isinstance(i, str) for i in ids):
        raise bad("order must be 1 to 30 ids")
    found = req.app.backend.workspace_order(ids, req.actor)
    return Response.json({"workspaces": found})


def delete(req: Request) -> Response:
    ident = _ident(req)
    _only(req, "expect_rev")
    expect = field(req, "expect_rev", int, required=False)
    req.app.backend.workspace_delete(ident, expect, req.actor)
    return Response.json({"deleted": True, "id": ident})
