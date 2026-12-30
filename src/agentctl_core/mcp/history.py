"""The tool `fleet_history`: with a query, a search of past conversations; without one, the
timeline."""

from __future__ import annotations

import importlib
from typing import Any

from agentctl_core.agents import records
from agentctl_core.hosts import route
from agentctl_core.kernel.clock import iso
from agentctl_core.mcp import results
from agentctl_core.mcp.identity import Caller
from agentctl_core.timeline import groupmap, remote

SINCE_MAX_S = 30 * 86400
LIMIT = 100
LIMIT_MAX = 300
SEARCH_LIMIT = 20
SEARCH_MAX = 50
NOTE = (
    "From the fleet's journal: text is redacted and cut; "
    "prompts typed in a terminal are not recorded."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "maxLength": 200, "minLength": 1},
        "target": {"type": "string", "maxLength": 200, "minLength": 1},
        "group": {"type": "string", "maxLength": 80},
        "host": {"type": "string", "maxLength": 64},
        "since": {"type": "string", "maxLength": 16},
        "kinds": {"type": "array", "items": {"type": "string", "maxLength": 80}, "maxItems": 20},
        "limit": {"type": "integer", "minimum": 1, "maximum": LIMIT_MAX},
    },
    "additionalProperties": False,
}


def handler(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    if "query" in args:
        found = route.search(args["query"], limit=min(args.get("limit", SEARCH_LIMIT), SEARCH_MAX))
        note = {"note": results.DATA_NOTE} if found.hits else {}
        return {**results.compact(found), **note}
    return _timeline(args)


def _timeline(args: dict[str, Any]) -> dict[str, Any]:
    span = groupmap.since_seconds(args.get("since", "24h"), SINCE_MAX_S)
    scope = groupmap.scope_of(args.get("target"), args.get("group"), args.get("host"))
    now = records.context().clock.now()
    page = remote.page(
        scope,
        (iso(now - span), iso(now)),
        args.get("kinds") or None,
        min(args.get("limit", LIMIT), LIMIT_MAX),
    )
    summary = importlib.import_module("agentctl_core.timeline.derive").summary
    events = [
        {
            "ts": event.ts,
            "kind": event.kind,
            "ref": event.ref,
            "host": event.host,
            "group": event.group,
            "summary": summary(event),
        }
        for event in page.events
    ]
    return results.compact(
        {"events": events, "more": page.more, "stale": list(page.stale), "note": NOTE}
    )
