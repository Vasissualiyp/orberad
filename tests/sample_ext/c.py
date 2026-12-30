"""`sample-c`: a kind of timeline event, a kind of notification and a channel."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import NotifyChannel, NotifyKind, TimelineKind

FIELDS = {"type": "object", "properties": {"n": {"type": "integer"}}}

SENT: list[tuple[str, str, dict[str, Any]]] = []
# The service `core.notify`, known once boot is over (None where nothing provides it).
SERVICES: dict[str, Any] = {}


def send(note: dict[str, Any], target: dict[str, Any]) -> None:
    SENT.append((note["kind"], note["title"], target))


class Extension:
    id = "sample-c"
    owner = "sample-c"

    def register(self, api: Any) -> None:
        kind = TimelineKind("x.sample-c.ping", FIELDS, glyph="P", retention="short")
        api.points.contribute("core.timeline_kinds", kind)
        api.points.contribute("core.notify_kinds", NotifyKind("sample-c.ping", "Sample ping"))
        api.points.contribute("core.notify_channels", NotifyChannel("sample-c.log", send))

        def find(booted: Any) -> None:
            SERVICES["notify"] = booted.services.get("core.notify", ">=1,<2")

        api.on_ready(find)


CONTRIBUTOR = Extension()
