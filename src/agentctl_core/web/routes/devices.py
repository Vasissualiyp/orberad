"""The paired devices and their revocation."""

from __future__ import annotations

from agentctl_core.auth import CHANNEL
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.codec import to_dict
from agentctl_core.web.http import Request, Response
from agentctl_core.web.pipeline.stepup import demand
from agentctl_core.web.pipeline.trust import login_context
from agentctl_core.web.routes.channels import about
from agentctl_core.web.routes.session import (
    announce_revoked,
    bad,
    cleared_cookie,
    field,
)

# A device this young is pointed out to the others.
NEW_FOR_S = 86400.0


def get(req: Request) -> Response:
    sessions = req.app.sessions
    announce_revoked(req, sessions.sweep())  # overdue devices are not listed
    current = req.device.id if req.device else None
    devices = [
        to_dict(d)
        | {"current": d.id == current}
        | ({"channel": about(req, d)} if d.method.startswith(CHANNEL) else {})
        for d in sessions.devices()
    ]
    status = req.app.pairing.status()
    pairing = {name: status[name] for name in ("locked", "until", "outstanding")}
    return Response.json(
        {"devices": devices, "revoked": sessions.revoked(), "pairing": pairing, "new": _new(req)}
        | {"now": iso(req.app.clock.now())}
    )


def _unproven(req: Request, ids: list[str]) -> Response | None:
    """Signing other devices out needs a fresh proof where the owner has a method for one, else a
    stolen session could shut the owner out. A device is spared the question when it answers the
    notice about a new device, which must be quick; only the server says what is new."""
    others = [i for i in ids if req.device is None or i != req.device.id]
    if not others:
        return None
    if field(req, "from_notice", bool, required=False) is True and set(others) <= set(_new(req)):
        return None
    return demand(req.app, req.device, login_context(req), enrolled_only=True)


def _new(req: Request) -> list[str]:
    """The devices other than the caller's that signed in within the last day."""
    since = req.app.clock.now() - NEW_FOR_S
    own = req.device.id if req.device else None
    devices = req.app.sessions.devices()
    return [d.id for d in devices if d.id != own and parse(d.created) >= since]


def revoke(req: Request) -> Response:
    device_id = req.params["id"]
    own = req.device is not None and device_id == req.device.id
    if own and field(req, "confirm_self", bool, required=False) is not True:
        raise Refused("confirm_required", "this is the device you are using; confirm it")
    keep = req.device.id if req.device else None
    ending = [device_id, *req.app.login.ended_with(device_id, keep=keep)]
    if (refusal := _unproven(req, ending)) is not None:
        return refusal
    device, *also = req.app.login.revoke(device_id, keep=keep)
    announce_revoked(req, [device, *also])
    out = Response.json({"revoked": device, "also": also, "self": own})
    if own:
        out.cookies = [cleared_cookie(req)]
    return out


REVOKE_MAX = 100


def revoke_many(req: Request) -> Response:
    """Several devices with one confirmation. Ids that are not active are passed over."""
    ids = field(req, "ids", list)
    if not 0 < len(ids) <= REVOKE_MAX or not all(isinstance(i, str) and i for i in ids):
        raise bad(f"ids must be 1 to {REVOKE_MAX} device ids")
    if field(req, "confirm", bool, required=False) is not True:
        raise Refused("confirm_required", "confirm is missing")
    active = {d.id for d in req.app.sessions.devices()}
    wanted = [i for i in dict.fromkeys(ids) if i in active]
    current = req.device.id if req.device else None
    own = current in wanted
    if own and field(req, "confirm_self", bool, required=False) is not True:
        raise Refused("confirm_required", "this is the device you are using; confirm it")
    ending = [i for one in wanted for i in req.app.login.ended_with(one, keep=current)]
    if (refusal := _unproven(req, [*wanted, *ending])) is not None:
        return refusal
    wanted.sort(key=lambda i: i == current)  # the caller's own goes last
    found = [d for i in wanted for d in req.app.login.revoke(i, keep=current)]
    gone = list({d.id: d for d in found}.values())  # one may have ended with another's machine
    announce_revoked(req, gone)
    out = Response.json({"revoked": gone, "self": own})
    if own:
        out.cookies = [cleared_cookie(req)]
    return out
