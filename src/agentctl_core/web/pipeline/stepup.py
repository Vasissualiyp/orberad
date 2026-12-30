"""Stage 8a: a route that changes who can sign in needs a fresh proof that it is the owner."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentctl_core.web.http import Response
from agentctl_core.web.pipeline import trust

if TYPE_CHECKING:
    from agentctl_core.auth.types import Device, LoginContext
    from agentctl_core.web.pipeline.run import Exchange


def demand(
    app: Any, device: Device | None, ctx: LoginContext, *, enrolled_only: bool = False
) -> Response | None:
    """What to answer a device without a fresh proof; None when it may go on. `enrolled_only`:
    ask only where a passkey or a password can be used, not for a code from the host alone."""
    auth = app.auth
    methods: list[str] = []
    if auth is not None:
        if device is not None:
            # The setup device exists only during setup; redeeming the setup code is its proof.
            if device.id == "setup" and auth.setup is not None:
                return None
            if auth.stepup.fresh(device.id) is not None:
                return None
        methods = app.login.step_up_methods(ctx)
    if enrolled_only and not set(methods) - {"code"}:
        return None
    window = {"window": auth.stepup.window} if auth is not None else {}
    return Response.error(403, "confirm it is you", "step_up", methods=methods, **window)


def stage(ex: Exchange) -> Response | None:
    if not ex.route.policy.step_up:
        return None
    return demand(ex.app, ex.device, trust.login_context(ex))
