"""A pairing code for another browser."""

from __future__ import annotations

from agentctl_core.auth.pairing import link
from agentctl_core.kernel.clock import iso
from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import field, qr_data_url

OUTSTANDING_MAX = 5


def create(req: Request) -> Response:
    name = field(req, "name", required=False) or "device"
    role = "viewer" if field(req, "viewer", bool, required=False) else "owner"
    by = req.device.id if req.device else None
    pairing = req.app.pairing
    code = pairing.create(name=name, role=role, by=by, limit=OUTSTANDING_MAX)
    url = link(req.origin, code.code)
    return Response.json(
        {
            "code": code.code,
            "link": url,
            "qr": qr_data_url(url),
            "expires_at": iso(code.expires_at),
            "expires_in_s": max(0, int(code.expires_at - req.app.clock.now())),
            "role": code.role,
            "name": code.name,
        }
    )
