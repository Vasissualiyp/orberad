"""Which sign-in methods an identity can be added for, as this server is set up."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentctl_core.auth.login import counted_as
from agentctl_core.kernel.errors import NotFound

if TYPE_CHECKING:
    from agentctl_core.web.http import Request


def identity_methods(req: Request, methods: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The `id` and `label` of the methods of identities that are switched on: their settings can
    work, and the listener and address they need are there."""
    plan = req.app.auth.plan if req.app.auth else None
    trusts = {f"listener:{x.trust}" for x in (plan.listeners if plan else ())}
    found = []
    for method in methods:
        try:
            provider = req.app.login.provider(method["id"])
        except NotFound:  # pairing is no provider
            continue
        if counted_as(provider) is None:
            continue
        needs = getattr(provider, "needs", frozenset())
        if any(n.startswith("listener:") and n not in trusts for n in needs):
            continue
        if "public_url" in needs and not (plan and plan.public_url):
            continue
        found.append({"id": provider.id, "label": provider.label})
    return found
