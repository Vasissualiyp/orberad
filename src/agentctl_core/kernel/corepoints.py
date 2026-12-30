"""Define the core extension points and check what is contributed to them."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from agentctl_core.kernel.contrib import BROWSER_FEATURES, CORE_POINTS
from agentctl_core.kernel.errors import PointError
from agentctl_core.kernel.points import Points

_CHANNEL_ID = re.compile(r"(?=.{1,60}\Z)[a-z0-9-]+(\.[a-z0-9-]+)+")


def _field(item: Any, name: str) -> Any:
    return item.get(name) if isinstance(item, Mapping) else getattr(item, name, None)


def _route(item: Any, owner: str) -> None:
    if item.policy.own_rate and item.policy.rate in (None, "post"):
        raise PointError(f"own_rate needs a rate category besides post: {item.path}")
    if owner == "core":
        return
    path = item.path
    inside = path.startswith((f"/api/x/{owner}/", f"/x/{owner}/"))
    if not inside or ".." in path.split("/"):
        raise PointError(f"a route of {owner} must be under /api/x/{owner}/ or /x/{owner}/: {path}")


def _named(point: str, attribute: str, prefix: str) -> Callable[[Any, str], None]:
    """A plugin's item must carry its owner in its name; `prefix` has {owner} in it."""

    def check(item: Any, owner: str) -> None:
        wanted = prefix.format(owner=owner)
        name = getattr(item, attribute)
        if owner != "core" and not name.startswith(wanted):
            raise PointError(f"{point}: {name!r} of {owner} must start with {wanted!r}")

    return check


def _sse_event(item: Any, owner: str) -> None:
    _named("core.sse_events", "name", "{owner}.")(item, owner)
    if item.role not in SSE_ROLES:
        raise PointError(f"core.sse_events: role of {item.name!r} must be one of {SSE_ROLES}")


def _protocol(
    point: str, attributes: tuple[str, ...], methods: tuple[str, ...]
) -> Callable[[Any, str], None]:
    def check(item: Any, owner: str) -> None:
        missing = [a for a in attributes if _field(item, a) is None]
        missing += [m for m in methods if not callable(_field(item, m))]
        if missing:
            raise PointError(f"{point}: an item of {owner} lacks {', '.join(missing)}")

    return check


def _assets(item: Any, owner: str) -> None:
    unknown = [name for name in item.permissions if name not in BROWSER_FEATURES]
    if unknown:
        raise PointError(f"core.assets: {owner} asks for unknown browser features {unknown}")
    if owner != "core" and item.surface == "login" and item.permissions:
        raise PointError(f"core.assets: {owner} may not ask for browser features on the login page")


SSE_ROLES = ("viewer", "owner")


def _host_field(item: Any, owner: str) -> None:
    if item.id in ("status", "bad") or (
        owner not in ("core", item.id) and not item.id.startswith(f"{owner}.")
    ):
        raise PointError(f"core.host_fields: {item.id!r} of {owner} must be {owner}[.<name>]")


def _card_field(item: Any, owner: str) -> None:
    refresh = item.refresh
    if refresh is not None and owner != "core" and not refresh.startswith(f"{owner}."):
        raise PointError(f"core.card_fields: {item.id} may refresh on {owner}.* events only")


def _person_channel(item: Any, owner: str) -> None:
    if not _CHANNEL_ID.fullmatch(item.id) or owner not in ("core", item.id.partition(".")[0]):
        text = f"core.person_channels: {item.id!r} of {owner} must be {owner}.<name>"
        raise PointError(f"{text}, of a-z 0-9 . - and at most 60")
    title = item.title
    if not (isinstance(title, str) and title.strip() and len(title) <= 40 and title.isprintable()):
        raise PointError(f"core.person_channels: the title of {item.id} is 1 to 40 characters")


VALIDATORS: dict[str, Callable[[Any, str], None]] = {
    "core.routes": _route,
    "core.assets": _assets,
    "core.mcp_tools": _named("core.mcp_tools", "name", "{owner}_"),
    "core.transports": _protocol("core.transports", ("id",), ("run",)),
    "core.node_ops": _named("core.node_ops", "op", "{owner}."),
    "core.card_fields": _card_field,
    "core.host_fields": _host_field,
    "core.doctor_checks": _named("core.doctor_checks", "id", "{owner}."),
    "core.launch_settings": _named("core.launch_settings", "id", "{owner}."),
    "core.timeline_kinds": _named("core.timeline_kinds", "type", "x.{owner}."),
    "core.sse_events": _sse_event,
    "core.person_channels": _person_channel,
    "core.harnesses": _protocol(
        "core.harnesses",
        ("id", "label", "caps"),
        ("launch", "on_hook", "scrape", "transcript", "answer", "submit"),
    ),
    "core.login_providers": _protocol(
        "core.login_providers",
        ("id", "label", "kind", "needs", "settings"),
        ("available", "begin", "verify", "enrol", "forget"),
    ),
}


def define_core_points(points: Any) -> None:
    """Define every core point, on the registry itself or through a contributor's recorder."""
    owner = {"owner": "core"} if isinstance(points, Points) else {}
    for name, item_type, key in CORE_POINTS:
        points.define(name, item_type, key=key, validate=VALIDATORS.get(name), **owner)


class CorePoints:
    """The first built-in contributor, so that the points exist in every process."""

    id = "core.points"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        define_core_points(api.points)
