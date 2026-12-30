"""A generated, deterministic backend, so that the web app runs with nothing else running."""

from __future__ import annotations

import secrets
from typing import Any

from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.contrib import Policy, Route, SseEvent
from agentctl_core.kernel.lazy import lazy
from agentctl_core.web.cardfields import CardFields, Refresher
from agentctl_core.web.fixture.backend import (
    FIXED_START,
    FixtureBackend,
    default_schemas,
    plugin_field,
)
from agentctl_core.web.fixture.data import REFS
from agentctl_core.web.fixture.plugins import FixtureManager
from agentctl_core.web.fixture.scenario import FILLER_EVENT, ScaledClock
from agentctl_core.web.hostfields import HostFields

__all__ = ["Fixture", "FixtureBackend", "agent_refs", "build"]

# method, path under /api/x/fixture/, handler in the control module
CONTROL = (
    ("POST", "step", "step"),
    ("POST", "reset", "reset"),
    ("GET", "state", "state"),
    ("POST", "fault", "fault"),
    ("POST", "host", "host"),
    ("POST", "streams/drop", "drop_streams"),
    ("POST", "plugins-safe", "plugins_safe"),
    ("POST", "plugins-job", "plugins_job"),
    ("POST", "message", "message"),
)


class Fixture:
    """The contributor: the fixture as `core.backend`, with its control routes."""

    id = "fixture"
    owner = "fixture"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def __init__(
        self,
        seed: int = 0,
        clock: str = "manual",
        speed: float = 1.0,
        crowd: int = 0,
        hostile: bool = True,
    ) -> None:
        if clock not in ("manual", "real"):
            raise ValueError(f"clock must be manual or real, not {clock!r}")
        if not speed > 0:
            raise ValueError("speed must be more than 0")
        if crowd < 0:
            raise ValueError("crowd must be 0 or more")
        # A new epoch every start, so that a browser page from before a restart reloads.
        self.backend = FixtureBackend(
            seed,
            FakeClock(FIXED_START) if clock == "manual" else ScaledClock(FIXED_START, speed),
            epoch=secrets.token_hex(3),
            crowd=crowd,
            hostile=hostile,
        )
        self.real = clock == "real"

    def register(self, api: Any) -> None:
        api.services.provide("core.backend", self.backend, version="1.0")
        plugins = FixtureManager(self.backend, self.backend.seed)
        api.services.provide("core.plugins", plugins, version="1.0")
        for method, path, name in CONTROL:
            api.points.contribute(
                "core.routes",
                Route(
                    method,
                    f"/api/x/{self.owner}/{path}",
                    lazy(f"agentctl_core.web.fixture.control:{name}"),
                    Policy(role="owner"),
                    doc="fixture control",
                ),
            )
        api.points.contribute("core.sse_events", SseEvent(FILLER_EVENT))
        api.points.contribute("core.card_fields", plugin_field())
        # The `core` settings are contributed by the parts that read them.
        for schema in default_schemas()[1:]:
            api.points.contribute("core.settings", schema)

        def ready(booted: Any) -> None:
            plugins.server_config = booted.config
            self.backend.card_fields = CardFields(booted.points.items("core.card_fields"))
            self.backend.host_fields = HostFields(booted.points.items("core.host_fields"))
            self.backend.schemas = (*booted.points.items("core.settings"), default_schemas()[0])
            self.backend.subscribe(api.bus.publish)
            fields = self.backend
            Refresher(lambda: fields.card_fields, fields.cards_changed).subscribe(api.bus)
            if self.real:
                self.backend.start_ticking()

        api.on_ready(ready)


def agent_refs() -> dict[str, str]:
    """The agents by what they are for: {"permission": "box1/claude-fx02", ...}."""
    return dict(REFS)


def build(
    *,
    seed: int = 0,
    clock: str = "manual",
    speed: float = 1.0,
    crowd: int = 0,
    hostile: bool = True,
) -> tuple[Any, Fixture]:
    """A backend and the contributor that serves it."""
    contributor = Fixture(seed, clock, speed, crowd, hostile)
    return contributor.backend, contributor
