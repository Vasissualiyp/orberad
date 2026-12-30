"""Turn a journal event into a timeline event, or into nothing."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentctl_core.kernel.contrib import TimelineKind
from agentctl_core.kernel.types import Event
from agentctl_core.model import ids
from agentctl_core.model.types import TimelineEvent

CUT = 120
SUMMARY_MAX = 160

# journal name -> (timeline kind, retention class, data keys)
_SOURCES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "agent.added": ("agent.started", "long", ("to", "title")),
    "agent.changed": ("agent.state", "normal", ("from", "to", "event")),
    "agent.removed": ("agent.removed", "long", ("title",)),
    "agent.sent": ("agent.sent", "normal", ("text", "surface", "from", "hop")),
    "agent.answered": ("agent.answered", "normal", ("what", "choice", "surface")),
    "agent.renamed": ("agent.renamed", "long", ("name",)),
    "agent.model_switched": ("agent.model", "normal", ("model",)),
    "agent.handoff": ("agent.handoff", "long", ("to", "kind")),
    "agent.duplicated": ("agent.duplicated", "long", ("to", "kind")),
    "agent.revived": ("agent.revived", "long", ()),
    "agent.continued": ("agent.continued", "long", ()),
    "agent.deleted": ("agent.deleted", "long", ()),
    "agent.uploaded": ("agent.uploaded", "normal", ("name", "bytes")),
    "agent.published": ("agent.published", "normal", ("name", "bytes")),
    "group.changed": ("group.changed", "long", ("op", "group")),
    "host.up": ("host.up", "short", ("status",)),
    "host.down": ("host.down", "short", ("status",)),
}
BUILTIN: dict[str, str] = {kind: retention for kind, retention, _keys in _SOURCES.values()}

_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
}


@dataclass(frozen=True)
class DeriveCtx:
    host: str  # this machine
    plugin_kinds: Mapping[str, TimelineKind]  # from core.timeline_kinds


def retention_of(kind: str, ctx: DeriveCtx) -> str:
    plugin = ctx.plugin_kinds.get(kind)
    return BUILTIN.get(kind) or (plugin.retention if plugin else "normal")


def _scalar(key: str, value: Any) -> Any:
    """A value fit to be kept, or None."""
    if isinstance(value, str):
        if key == "text":
            value = value.strip().partition("\n")[0].rstrip()
        return value[:CUT]
    return value if isinstance(value, (bool, int, float)) else None


def _picked(data: Mapping[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    found = {key: _scalar(key, data.get(key)) for key in keys}
    return {key: value for key, value in found.items() if value is not None}


def _plugin_data(data: Mapping[str, Any], kind: TimelineKind) -> dict[str, Any]:
    out = {}
    for key, rule in (kind.fields.get("properties") or {}).items():
        wanted = rule.get("type") if isinstance(rule, Mapping) else None
        types = _TYPES.get(wanted) if isinstance(wanted, str) else None
        value = data.get(key)
        # A bool is an int in Python, not in JSON.
        if types and isinstance(value, types) and isinstance(value, bool) == (bool in types):
            out[key] = value[:CUT] if isinstance(value, str) else value
    return out


def _ref(scope: str | None) -> tuple[str | None, str | None]:
    """(ref, host) of a scope of the form host/key."""
    host, sep, key = (scope or "").partition("/")
    if sep and ids.valid_host(host) and ids.valid_key(key):
        return scope, host
    return None, None


def derive(event: Event, ctx: DeriveCtx) -> TimelineEvent | None:
    source = _SOURCES.get(event.name)
    if source:
        kind, _retention, keys = source
        data = _picked(event.data, keys)
        if kind == "agent.state":
            old, new = data.get("from"), data.get("to")
            if not (isinstance(old, str) and isinstance(new, str) and old and new and old != new):
                return None
    elif event.name.startswith("x.") and event.name in ctx.plugin_kinds:
        kind, data = event.name, _plugin_data(event.data, ctx.plugin_kinds[event.name])
    else:
        return None
    ref, host = _ref(event.scope)
    if kind in ("host.up", "host.down"):
        named = event.data.get("host")
        if isinstance(named, str) and ids.valid_host(named):
            host = named
    return TimelineEvent(
        ts=event.ts,
        kind=kind,
        ref=ref,
        host=host or ctx.host,
        data=data,
        id=f"{ctx.host}:{event.id}",
    )


def summary(ev: TimelineEvent) -> str:
    """One line for a terminal or an agent."""
    data = ev.data
    if ev.kind == "agent.state":
        line = f"{data.get('from', '?')} -> {data.get('to', '?')}"
        if data.get("event"):
            line += f" ({data['event']})"
    elif ev.kind == "agent.sent":
        line = f"sent: {data.get('text', '')}"
    elif ev.kind == "agent.answered":
        line = f"answered {data.get('what', '')}"
    else:
        line = " ".join([ev.kind, *(f"{key}={data[key]}" for key in sorted(data))])
    return " ".join(line.split())[:SUMMARY_MAX]
