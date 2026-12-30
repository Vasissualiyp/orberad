"""Handoff, duplicate, revive and delete, and the search over past work."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentctl_core.model.types import MARK_STATES, DuplicateSpec, HandoffSpec
from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import bad, confirmed, field, number

NOTE_MAX = 4000
PROMPT_MAX = 4000
DELETE_MAX = 200
QUERY_MAX = 200


def _text(req: Request, name: str, limit: int = 200) -> str | None:
    value = field(req, name, required=False)
    if value is not None and len(value) > limit:
        raise bad(f"{name} is longer than {limit} characters")
    return value or None


def preview(req: Request) -> Response:
    given = {n: req.arg(n) or None for n in ("kind", "model", "host", "cwd")}
    spec = HandoffSpec(**given, transcript=req.arg("transcript", "1") != "0")
    return Response.json(req.app.backend.handoff_preview(req.params["ref"], spec, req.actor))


def handoff(req: Request) -> Response:
    given: dict[str, Any] = {
        n: _text(req, n, 4096) for n in ("kind", "model", "host", "cwd", "mark_old", "expect_since")
    }
    if given["mark_old"] not in (None, *MARK_STATES[:2]):
        raise bad("mark_old must be done, idle or nothing")
    for name, default in (("transcript", True), ("close_source", False)):
        value = field(req, name, bool, required=False)
        given[name] = default if value is None else value
    if given["close_source"] and not given["expect_since"]:
        raise bad("close_source needs expect_since: the state the source was seen in")
    given["note"] = _text(req, "note", NOTE_MAX) or ""
    confirmed(req)
    spec = HandoffSpec(**given)
    return Response.json(req.app.backend.handoff(req.params["ref"], spec, req.actor))


def duplicate(req: Request) -> Response:
    spec = DuplicateSpec(
        prompt=_text(req, "prompt", PROMPT_MAX),
        cwd=_text(req, "cwd", 4096),
        **{n: _text(req, n) for n in ("model", "name", "host", "expect_since")},
    )
    confirmed(req)
    return Response.json({"card": req.app.backend.duplicate(req.params["ref"], spec, req.actor)})


def revive(req: Request) -> Response:
    expect = field(req, "expect_since")
    confirmed(req)
    return Response.json({"card": req.app.backend.revive(req.params["ref"], expect, req.actor)})


def delete(req: Request) -> Response:
    expect = field(req, "expect_since")
    confirmed(req)
    ref = req.app.backend.delete(req.params["ref"], expect, req.actor)
    return Response.json({"deleted": True, "ref": ref})


def delete_dead(req: Request) -> Response:
    body = req.json if isinstance(req.json, Mapping) else {}
    refs = body.get("refs")
    if (
        not isinstance(refs, list)
        or not 0 < len(refs) <= DELETE_MAX
        or not all(isinstance(r, str) and 0 < len(r) <= 200 for r in refs)
    ):
        raise bad(f"refs must be 1 to {DELETE_MAX} agent refs")
    dry_run = field(req, "dry_run", bool, required=False) is True
    if not dry_run:
        confirmed(req)
    results = req.app.backend.delete_dead(tuple(refs), req.actor, dry_run=dry_run)
    deleted = sum(1 for r in results if r.deleted)
    return Response.json({"deleted": deleted, "dry_run": dry_run, "results": results})


def search(req: Request) -> Response:
    query = req.arg("q", "")
    if not query or len(query) > QUERY_MAX:
        raise bad(f"q must be 1 to {QUERY_MAX} characters")
    found = req.app.backend.search(
        query, scope=req.arg("scope") or None, limit=number(req, "limit", 50, 1, 200)
    )
    return Response.json(found)


def sessions(req: Request) -> Response:
    given = {n: req.arg(n) or None for n in ("host", "kind", "cwd")}
    query = req.arg("q") or None
    if query and len(query) > QUERY_MAX:
        raise bad(f"q is longer than {QUERY_MAX} characters")
    limit = number(req, "limit", 50, 1, 200)
    return Response.json(req.app.backend.sessions(**given, query=query, limit=limit))
