"""The machines."""

from __future__ import annotations

from orberad.web.hostfields import short
from orberad.web.http import Request, Response


def get(req: Request) -> Response:
    rows = req.app.backend.hosts()
    return Response.json({"hosts": rows if req.actor.role == "owner" else short(rows)})
