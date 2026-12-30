"""Person channels on the page: the linked chats, and the codes whose chats may answer."""

from __future__ import annotations

from typing import Any

from agentctl_core.auth import CHANNEL
from agentctl_core.auth.channels import CODES_MAX, pairing_for
from agentctl_core.auth.types import Device
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.codec import to_dict
from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import announce_revoked, field


def _titles(req: Request) -> dict[str, str]:
    return {item.id: item.title for item in req.app.points.items("core.person_channels")}


def about(req: Request, device: Device) -> dict[str, Any]:
    """{"id", "title", "answers"} of a linked chat, as the config says it now."""
    channel = device.method.removeprefix(CHANNEL)
    answers = channel in req.app.answer_from and device.x.get("answers") is True
    return {"id": channel, "title": _titles(req).get(channel, channel), "answers": answers}


def get(req: Request) -> Response:
    sessions = req.app.sessions
    announce_revoked(req, sessions.sweep())
    devices = sessions.devices()
    channels = [
        {
            "id": channel,
            "title": title,
            "answers_allowed": channel in req.app.answer_from,
            "links": [to_dict(d) for d in devices if d.method == CHANNEL + channel],
        }
        for channel, title in _titles(req).items()
    ]
    return Response.json({"channels": channels})


def code(req: Request) -> Response:
    """The one way to a code whose chat may answer: a person's device, freshly proven."""
    channel = req.params["id"]
    if channel not in _titles(req):
        raise NotFound("no such channel")
    assert req.device is not None  # an owner's route
    pairing = pairing_for(req.app.paths, channel, req.app.clock)
    name = field(req, "name", required=False) or ""
    made = pairing.create(name=name, by=req.device.id, limit=CODES_MAX)
    return Response.json(
        {
            "code": made.code,
            "expires_at": iso(made.expires_at),
            "expires_in_s": max(0, int(made.expires_at - req.app.clock.now())),
            "answers": channel in req.app.answer_from,
        }
    )
