"""Stage 7: what this device may do, and who is acting.

A viewer device reaches viewer and public routes only, whatever the method. An action marked
`human` needs the explicit mark of a click or a key press.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentctl_core.model.types import Actor
from agentctl_core.web.http import Response

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Exchange

VIA = ("click", "key")


def needs_body(ex: Exchange) -> bool:
    """Whether the mark of a person's action can only be in the body."""
    return ex.route.policy.human and ex.headers.get("x-actl-via") not in VIA


def _via(ex: Exchange) -> str | None:
    header = ex.headers.get("x-actl-via")
    if header in VIA:
        return header
    found = ex.json.get("via") if isinstance(ex.json, dict) else None
    return found if found in VIA else None


def stage(ex: Exchange) -> Response | None:
    policy, device = ex.route.policy, ex.device
    role = device.role if device else "viewer"
    if device and role != "owner" and policy.role == "owner":
        return Response.error(403, "a viewer can only look", "viewer")
    via = _via(ex) if policy.human else None
    if policy.human and (device is None or via is None):
        return Response.error(403, "this needs a click or a key press", "human_only")
    ex.actor = Actor(
        "web",
        human=policy.human,
        device=device.id if device else None,
        via=via,
        role=role,
    )
    return None
