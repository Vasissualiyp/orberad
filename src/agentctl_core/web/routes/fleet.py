"""The list of agents, live: the fleet, its event stream, what it watches, and `continue`."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from agentctl_core.kernel.errors import ActlError
from agentctl_core.web.hostfields import short
from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import bad, field
from agentctl_core.web.sse.hub import WATCH_MAX


def fleet(req: Request) -> Response:
    found = req.app.backend.fleet(all=req.arg("all") == "1")
    if req.actor.role != "owner":
        found = replace(found, hosts=short(found.hosts))
    return Response.json(found)


def _refs(refs: list[str]) -> list[str]:
    if len(refs) > WATCH_MAX or not all(0 < len(r) <= 200 for r in refs):
        raise bad(f"at most {WATCH_MAX} agents can be watched")
    return refs


async def events(req: Request) -> Response:
    hub = req.app.hub
    refs = _refs([r for value in req.query.get("watch", ()) for r in value.split(",") if r])
    device = req.device.id if req.device else ""
    role = req.device.role if req.device else "viewer"
    tab = (req.arg("tab") or "")[:64]
    stream = hub.reserve(device, tab=tab, every=req.arg("all") == "1")
    last_id = req.headers.get("last-event-id") or req.arg("lastEventId")
    try:
        opening = await asyncio.to_thread(
            hub.open, stream, refs, role=role, last_id=last_id, have=req.arg("have")
        )
    except BaseException:
        hub.release(stream)
        raise
    return Response.sse(hub.body(stream, opening))


def watch(req: Request) -> Response:
    refs = field(req, "agents", list)
    if not all(isinstance(r, str) for r in refs):
        raise bad("agents must be a list of refs")
    tab = field(req, "tab", required=False)
    req.app.hub.watch(req.device.id if req.device else "", _refs(refs), tab)
    return Response(status=204)


def continue_limited(req: Request) -> Response:
    kind = field(req, "kind", required=False)
    done = []
    for card in req.app.backend.fleet().cards:
        if card.word != "limited" or (kind and card.kind != kind):
            continue
        try:
            req.app.backend.act(card.ref, "continue", {}, req.actor)
        except ActlError:  # one that moved on does not stop the others
            continue
        done.append(card.ref)
    return Response.json({"continued": done})
