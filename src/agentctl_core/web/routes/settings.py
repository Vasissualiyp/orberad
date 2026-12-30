"""Settings and their schemas."""

from __future__ import annotations

from agentctl_core.kernel.types import Event
from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import field
from agentctl_core.web.settingsfile import file_only, viewer_schemas, viewer_values


def schema(req: Request) -> Response:
    found = file_only(req.app.points)
    owner = req.actor.role == "owner"
    return Response.json({"schemas": found if owner else viewer_schemas(found)})


def get(req: Request) -> Response:
    answer = req.app.backend.settings()
    if req.actor.role != "owner":  # paths, commands and addresses of the config files
        answer = viewer_values(answer, file_only(req.app.points))
    return Response.json(answer)


def save(req: Request) -> Response:
    owner = field(req, "owner")
    saved = req.app.backend.settings_save(
        owner,
        field(req, "values", dict),
        field(req, "expect_rev", int, required=False),
        req.actor,
    )
    data = {"owner": owner, "rev": saved.get("rev")}
    req.app.bus.publish(Event("settings.changed", data, origin="web"))
    return Response.json(saved)
