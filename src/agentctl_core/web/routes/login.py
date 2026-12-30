"""Logging in. Every failure looks the same, so that nothing can be learned from one."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from agentctl_core.auth import clean_name, client_key
from agentctl_core.auth.login import NEW_MACHINE, named_method
from agentctl_core.auth.sessions import marker_name, set_cookie
from agentctl_core.auth.setup import SetupState, setup_cookie_name
from agentctl_core.auth.types import Device, LoginContext
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Denied, Refused
from agentctl_core.model.types import Actor
from agentctl_core.web.http import Request, Response
from agentctl_core.web.pipeline.session import cookie
from agentctl_core.web.pipeline.trust import login_context as context
from agentctl_core.web.routes.session import cookie_header, insecure, marker_cookie, secure

# A refusal takes at least this long, so malformed and wrong codes are not told apart by time.
FAIL_FLOOR_S = 0.3
# What the login page learns of a method; nothing else a provider might add leaves the server.
METHOD_KEYS = ("id", "label", "kind", "ok", "reason", "totp", "auto", "offered")


def active_setup(req: Request) -> SetupState | None:
    setup = req.app.auth.setup if req.app.auth else None
    return setup if setup is not None and setup.state in ("waiting", "paired") else None


def public_host(req: Request) -> str:
    """The host of web.public_url as the running plan has it, or ""."""
    return (urlsplit(req.app.auth.plan.public_url).hostname or "") if req.app.auth else ""


def _logged_in(req: Request, token: str, device: Device) -> Response:
    out = Response.json({"ok": True})
    out.cookies = [cookie_header(req, token, device), marker_cookie(req, signed_out=False)]
    return out


def _refused(req: Request, category: str | None, started: float) -> Response:
    time.sleep(max(0.0, FAIL_FLOOR_S - (time.monotonic() - started)))
    if category:
        req.app.limiter.check(client_key(req.client), (category,))
    return Response.error(403, "not allowed", "denied")


def _confirm(body: Mapping[str, Any]) -> bool:
    return body.get("confirm_machine") is True


def _body(req: Request) -> Mapping[str, Any]:
    return req.json if isinstance(req.json, Mapping) else {}


def _name(body: Mapping[str, Any]) -> str | None:
    name = body.get("name")
    return name if isinstance(name, str) else None


def pair(req: Request) -> Response:
    started = time.monotonic()
    body = _body(req)
    code = body.get("code")
    try:
        if not isinstance(code, str):
            raise Denied("bad_code")
        token, device = req.app.login.pair(
            code,
            context(req),
            name=_name(body),
            confirm_machine=_confirm(body),
            confirm_method=named_method(body.get("confirm_method")),
        )
    except Denied:
        return _refused(req, "pairfail", started)
    return _logged_in(req, token, device)


def _setup_state(req: Request, ctx: LoginContext) -> dict[str, Any] | None:
    setup = active_setup(req)
    if setup is None:
        return None
    host = public_host(req)
    # What would work from this page: a passkey counts only under the public name, and neither
    # method may be set over plain HTTP.
    allowed = [
        name
        for name in setup.allowed
        if ctx.secure and (name != "passkey" or (ctx.rp_id != "" and ctx.rp_id == host))
    ]
    return {
        "paired": req.device is not None and req.device.id == "setup",
        "until": iso(setup.until),
        "total_s": setup.ttl,
        "allowed": allowed,
        "totp_required": setup.totp_required,
        "rp_id": host or ctx.rp_id,
    }


def _localhost(req: Request) -> str | None:
    """The same page under the name that passkeys accept, when this one is a loopback address."""
    parts = urlsplit(req.origin)
    if parts.hostname not in ("127.0.0.1", "::1"):
        return None
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://localhost{port}/login"


def state(req: Request) -> Response:
    """What the login page shows. It tells a stranger no more than which methods exist."""
    ctx = context(req)
    marker = marker_name(req.app.instance, secure(req))
    signed_out = cookie(req.headers.get("cookie", ""), marker) is not None
    methods = [
        {key: found[key] for key in METHOD_KEYS if key in found}
        for found in req.app.login.methods(ctx, signed_out=signed_out)
        if found["id"] == "pair" or found.get("enrolled") or found.get("offered")
    ]
    return Response.json(
        {
            "methods": methods,
            "setup": _setup_state(req, ctx),
            "insecure": insecure(req),
            "localhost": _localhost(req),
            "rp_id": ctx.rp_id,
        }
    )


def setup_code(req: Request) -> Response:
    """The one browser that gives the code of the terminal may add the first sign-in method."""
    started = time.monotonic()
    body = _body(req)
    code = body.get("code")
    setup = active_setup(req)
    token = None
    if setup is not None and isinstance(code, str):
        token = setup.redeem(code, name=clean_name(_name(body)) or None)
    req.app.audit.write(
        "setup.pair",
        result="ok" if token else "denied",
        actor=Actor(surface="web"),
        address=req.client,
    )
    if setup is None or token is None:
        return _refused(req, "pairfail", started)
    out = Response.json({"ok": True})
    name = setup_cookie_name(req.app.instance, secure(req))
    max_age = max(0, int(setup.until - req.app.clock.now()))
    out.cookies = [set_cookie(name, token, secure=secure(req), max_age=max_age)]
    return out


def callback(req: Request) -> Response:
    """Where an identity provider sends the browser back: the page finishes by its own POST."""
    from agentctl_core.web.pages import login_page

    return login_page(req)


def begin(req: Request) -> Response:
    started = time.monotonic()
    try:
        answer = req.app.login.begin(
            req.params["provider"], context(req), _body(req), purpose="login"
        )
    except (Denied, Refused):
        return _refused(req, None, started)
    return Response.json(answer)


def verify(req: Request) -> Response:
    started = time.monotonic()
    try:
        token, device = req.app.login.login(req.params["provider"], context(req), _body(req))
    except (Denied, Refused) as refusal:
        logging.getLogger("actl.web").info("login refused: %s", refusal.code)
        refused = _refused(req, None, started)
        if refusal.code == NEW_MACHINE:  # only a listed user learns this, to confirm the machine
            return Response.error(403, "confirm this machine once", NEW_MACHINE)
        return refused
    return _logged_in(req, token, device)
