"""What login adds to the registry: its rate limits and its server settings."""

from __future__ import annotations

from typing import Any

from agentctl_core.auth.ratelimit import BASE_LIMITS
from agentctl_core.kernel.config import DEFAULTS
from agentctl_core.kernel.contrib import RateCategory, SettingsSchema

SESSION_SETTINGS = {
    "web.session.idle_days": "Days without use after which a device session ends; 0 = never.",
    "web.session.absolute_days": "Days after pairing when a device session ends for good.",
    "web.session.step_up_s": "Seconds for which a proof that it is you stays valid.",
}
MINIMUM = {"web.session.step_up_s": 60}  # the others may be 0


def _schema() -> dict[str, Any]:
    session = DEFAULTS["web"]["session"]
    properties = {
        name: {
            "type": "number",
            "minimum": MINIMUM.get(name, 0),
            "default": session[name.rpartition(".")[2]],
            "description": description,
            "x-restart": True,
        }
        for name, description in SESSION_SETTINGS.items()
    }
    return {"type": "object", "properties": properties}


def _providers(api: Any) -> list[Any]:
    """The built-in sign-in methods. Tailscale's client reads the config files alone (never
    settings.json), which are known once everything is booted."""
    from agentctl_core.auth.passkey import PasskeyProvider
    from agentctl_core.auth.password import PasswordProvider
    from agentctl_core.auth.tailscale import Tailscale, TailscaleProvider

    booted: list[Any] = []
    api.on_ready(booted.append)
    return [
        PasskeyProvider(api.paths, api.clock),
        PasswordProvider(api.paths, api.clock),
        TailscaleProvider(lambda: Tailscale(booted[0].config)),
    ]


class Auth:
    id = "core.auth"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        for name, per_minute in BASE_LIMITS.items():
            api.points.contribute("core.rate_limits", RateCategory(name, per_minute))
        for provider in _providers(api):
            api.points.contribute("core.login_providers", provider)
        api.points.contribute("core.settings", SettingsSchema("core", "server", _schema()))
