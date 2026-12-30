"""Who is asking: the session route, logout, and what the other handlers share about requests."""

from __future__ import annotations

import base64
import io
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from agentctl_core import INTERFACE_VERSION
from agentctl_core.auth import csrf
from agentctl_core.auth.sessions import clear_cookie, cookie_name, marker_name, set_cookie
from agentctl_core.auth.types import Device
from agentctl_core.kernel.about import LICENSE, source_url
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.types import Event
from agentctl_core.web.http import HttpError, Request, Response
from agentctl_core.web.pipeline.host import LOOPBACK
from agentctl_core.web.pipeline.session import cookie

ABOUT = {"licence": "/about/licence", "source": "/about/source.tar.gz"}
# How long a browser that signed out is not signed in again by an ambient method.
MARKER_MAX_AGE = 30 * 86400


def bad(message: str) -> HttpError:
    return HttpError(400, "bad_request", message)


def confirmed(req: Request) -> None:
    if field(req, "confirm", bool, required=False) is not True:
        raise Refused("confirm_required", "confirm is missing")


def field(req: Request, name: str, kind: type = str, *, required: bool = True) -> Any:
    """One field of the JSON body, of the right type; None when it may be and is missing."""
    body = req.json if isinstance(req.json, Mapping) else {}
    value = body.get(name)
    if value is None:
        if required:
            raise bad(f"{name} is missing")
        return None
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise bad(f"{name} has the wrong type")
    return value


def number(req: Request, name: str, default: int, low: int, high: int) -> int:
    """A whole number from the query, within bounds."""
    text = req.arg(name)
    if text is None or not text:
        return default
    if not (text.isascii() and text.isdigit() and len(text) <= 9):
        raise bad(f"{name} must be a number")
    return max(low, min(high, int(text)))


def secure(req: Request) -> bool:
    return urlsplit(req.origin).scheme == "https"


def cookie_header(req: Request, token: str, device: Device) -> str:
    max_age = max(0, int(parse(device.expires_at) - req.app.clock.now()))
    name = cookie_name(req.app.instance, secure(req))
    return set_cookie(name, token, secure=secure(req), max_age=max_age)


def cleared_cookie(req: Request) -> str:
    return clear_cookie(cookie_name(req.app.instance, secure(req)), secure=secure(req))


def insecure(req: Request) -> bool:
    """Plain HTTP to anything but this computer: whoever is on the way reads everything."""
    return not secure(req) and (urlsplit(req.origin).hostname or "") not in LOOPBACK


def marker_cookie(req: Request, *, signed_out: bool) -> str:
    """Set after signing out, cleared after signing in."""
    name = marker_name(req.app.instance, secure(req))
    if not signed_out:
        return clear_cookie(name, secure=secure(req))
    return set_cookie(name, "1", secure=secure(req), max_age=MARKER_MAX_AGE)


def qr_data_url(text: str) -> str:
    """A QR code as an image the page can show; white under it in every theme."""
    import segno

    buffer = io.BytesIO()
    code = segno.make(text, error="m", micro=False)
    code.save(buffer, kind="svg", scale=4, border=2, xmldecl=False, light="#fff", dark="#000")
    return "data:image/svg+xml;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def session_token(req: Request) -> str | None:
    """The token of this request's session, from its cookie."""
    token = cookie(req.headers.get("cookie", ""), cookie_name(req.app.instance, secure(req)))
    found = req.app.sessions.lookup(token) if token else None
    same = found is not None and req.device is not None and found.id == req.device.id
    return token if same else None


def announce_revoked(req: Request, devices: list[Device]) -> None:
    for device in devices:
        req.app.bus.publish(Event("device.revoked", {"id": device.id}, origin="web"))


def own_host(req: Request) -> str:
    return next((h.name for h in req.app.backend.hosts() if h.local), "")


def get(req: Request) -> Response:
    token = session_token(req)
    if req.device is None or token is None:
        raise HttpError(401, "auth", "not logged in")
    app = req.app
    return Response.json(
        {
            "device": req.device,
            "role": req.device.role,
            "csrf": csrf.token_for(token),
            "instance": app.instance,
            "version": app.version,
            "build": app.build,
            "interface": INTERFACE_VERSION,
            "host": own_host(req),
            "public_url": app.public_url,
            "epoch": app.backend.epoch,
            "read_only": req.device.role != "owner",
            "features": getattr(app.backend, "features", dict)(),  # backends may name none
            "license": LICENSE,
            "source": source_url(),
            "about": ABOUT,
            "insecure": insecure(req),
            "exposure": app.auth.plan.cls if app.auth else "local",
        }
    )


def logout(req: Request) -> Response:
    out = Response.json({"ok": True})
    if req.device is not None:
        announce_revoked(req, [req.app.login.logout(req.device.id)])
    out.cookies = [cleared_cookie(req), marker_cookie(req, signed_out=True)]
    return out
