"""Stage 10: one audit line for a request of an audited route, whatever came of it."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentctl_core.web.http import Response
    from agentctl_core.web.pipeline.run import Exchange


# what is kept of a text field under Policy.audit_text False: an id, not a title
ID = re.compile(r"[A-Za-z0-9_.:/@-]{1,64}")


def _arguments(ex: Exchange) -> dict[str, Any] | None:
    """The request's fields (the audit log redacts and cuts them); never a raw body."""
    if ex.route.policy.audit == "settings":
        return _names(ex.json)
    if isinstance(ex.json, dict):
        return ex.json
    if ex.scope.query:
        return {"query": ex.scope.query}
    return None


def _names(body: Any) -> dict[str, Any] | None:
    """Which settings were sent, never what to: any of them may be a secret."""
    if not isinstance(body, dict):
        return None
    values = body.get("values")
    names = sorted(values) if isinstance(values, dict) else []
    return {"owner": body.get("owner"), "names": names, "expect_rev": body.get("expect_rev")}


def _code(response: Response) -> str | None:
    if response.status < 400 or not response.body:
        return None
    try:
        found = json.loads(response.body).get("code")
    except (ValueError, AttributeError):
        return None
    return found if isinstance(found, str) else None


def _shapes(args: dict[str, Any] | None) -> dict[str, Any] | None:
    """Policy.audit_text False: the field names with ids, numbers and lengths, never a text."""
    if args is None:
        return None
    out: dict[str, Any] = {}
    for name, value in args.items():
        if value is None or isinstance(value, (bool, int, float)):
            out[name] = value
        elif isinstance(value, str):
            out[name] = value if ID.fullmatch(value) else f"<{len(value)} characters>"
        elif isinstance(value, (list, tuple, dict)):
            out[name] = f"<{len(value)} {'fields' if isinstance(value, dict) else 'items'}>"
        else:
            out[name] = "<value>"
    return out


def stage(ex: Exchange, response: Response) -> None:
    if not ex.admitted or ex.route.policy.audit is None:
        return
    status = response.status
    result = "ok" if status < 400 else "denied" if status in (401, 403, 429) else "error"
    params = ex.match.params
    ex.app.audit.write(
        ex.route.policy.audit,
        result=result,
        actor=ex.actor,
        device_name=ex.device.name if ex.device else None,
        address=ex.client,
        target=params.get(ex.route.policy.audit_target or "")
        or params.get("ref")
        or params.get("id"),
        args=_arguments(ex) if ex.route.policy.audit_text else _shapes(_arguments(ex)),
        code=_code(response),
    )
