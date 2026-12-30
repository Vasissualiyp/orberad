"""A panel, a kind of timeline event, a kind of notification and a channel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentctl_core.kernel.contrib import (
    AssetBundle,
    NotifyChannel,
    NotifyKind,
    PanelType,
    Policy,
    Route,
    TimelineKind,
)
from agentctl_core.kernel.types import Event

ID = "tally"
STATIC = Path(__file__).resolve().parent / "static"
EVENT = f"x.{ID}.count"
NOTE = f"{ID}.ping"
FIELDS = {"type": "object", "properties": {"n": {"type": "integer"}}}
KEPT = 50


def panel_state(state: Any) -> dict[str, int]:
    """What a workspace keeps of the panel."""
    n = state.get("n", 0) if isinstance(state, dict) else None
    if type(n) is not int or n < 0:
        raise ValueError("a counter keeps one number, n")
    return {"n": n}


class Plugin:
    id = ID
    owner = ID

    def register(self, api: Any) -> None:
        journal, log = api.journal, api.store("notes")
        services: dict[str, Any] = {}

        def count(request: Any) -> Any:
            """Record a count of one agent on the timeline and tell the devices."""
            from agentctl_core.web.http import Response  # only the server has the web packages

            data = request.json if isinstance(request.json, dict) else {}
            ref, n = data.get("ref"), data.get("n")
            if not isinstance(ref, str) or type(n) is not int:
                return Response.error(400, "a count needs ref and n", "bad_request")
            journal().append(Event(EVENT, {"n": n}, scope=ref, origin=f"plugin:{ID}"))
            notify = services.get("notify")
            sent = notify.note(NOTE, f"Counted to {n}", ref=ref) if notify else None
            return Response.json({"note": sent})

        def keep(note: dict[str, Any], target: dict[str, Any]) -> None:
            row = [note["kind"], note["title"]]
            log.update(lambda old: {"notes": [*old.get("notes", []), row][-KEPT:]})

        def find(booted: Any) -> None:
            services["notify"] = booted.services.get("core.notify", ">=1,<2")

        api.on_ready(find)
        add = api.points.contribute
        add("core.routes", Route("POST", f"/api/x/{ID}/count", count, Policy(role="owner")))
        add("core.assets", AssetBundle(ID, str(STATIC), entries=("panel.js",)))
        add("core.panel_types", PanelType(f"{ID}.counter", panel_state))
        add("core.timeline_kinds", TimelineKind(EVENT, FIELDS, glyph="T", retention="short"))
        add("core.notify_kinds", NotifyKind(NOTE, "Tally counted"))
        add("core.notify_channels", NotifyChannel(f"{ID}.log", keep))
