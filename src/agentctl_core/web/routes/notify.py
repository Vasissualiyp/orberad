"""The routes of notifications and the service worker.

Every route acts on the device that calls it. routes() runs while the built-ins register, so
the notification modules are imported inside the handlers.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.kernel.lazy import lazy
from agentctl_core.web.http import HttpError, Request, Response

WORKER_DIR = Path(__file__).resolve().parent.parent / "static" / "notify"
MAX_BODY = 8192
MUTE_MAX_MINUTES = 10080
VENDOR_NOTE = "Push messages pass through your browser vendor's push service (encrypted)."


def routes() -> list[Route]:
    def handler(name: str) -> Any:
        return lazy(f"agentctl_core.web.routes.notify:{name}")

    def post(name: str, rate: str, **policy: Any) -> Route:
        rules = Policy(role="viewer", rate=rate, max_body=MAX_BODY, **policy)
        return Route("POST", f"/api/notify/{name}", handler(name), rules)

    return [
        Route("GET", "/api/notify", handler("state"), Policy(role="viewer", body="none")),
        post("subscribe", "push"),
        post("unsubscribe", "push"),
        post("settings", "push"),
        post("mute", "push"),
        post("test", "pushtest"),
        post("presence", "presence", own_rate=True),
        Route("GET", "/sw.js", handler("worker"), Policy(role="public", body="none")),
        Route(
            "GET", "/manifest.webmanifest", handler("manifest"), Policy(role="public", body="none")
        ),
    ]


def _bad(message: str) -> HttpError:
    return HttpError(400, "bad_request", message)


def _field(req: Request, name: str, kind: type) -> Any:
    # not at import: listing the routes must load no other handler module
    from agentctl_core.web.routes.session import field

    return field(req, name, kind)


def _runner(req: Request) -> Any:
    return req.app.services.require("core.notify", ">=1,<2").runner


def _only(data: Any, *names: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise _bad("an object is expected")
    extra = sorted(set(data) - set(names))
    if extra:
        raise _bad(f"unknown field: {extra[0][:40]}")
    return data


def _audit(req: Request, action: str, service: str | None) -> None:
    """By hand: the policy's audit would record the body, endpoint and keys included."""
    req.app.audit.write(
        action,
        result="ok",
        actor=req.actor,
        device_name=req.device.name if req.device else None,
        address=req.client,
        args={"service": service},
    )


def state(req: Request) -> Response:
    from agentctl_core.notify import webpush

    store, device = _runner(req).store, req.actor.device
    available = webpush.available()
    subscription = store.subscription(device)
    kinds = req.app.points.items("core.notify_kinds")
    channels = req.app.points.items("core.notify_channels")
    return Response.json(
        {
            "available": available,
            "key": store.vapid()[1] if available else None,
            "subscribed": subscription is not None,
            "service": subscription.get("service") if subscription else None,
            "settings": store.settings(device),
            "kinds": [{"id": k.id, "title": k.title, "default": k.default} for k in kinds],
            "channels": [{"id": c.id, "per_device": c.per_device} for c in channels],
            "vendor_note": VENDOR_NOTE,
        }
    )


def subscribe(req: Request) -> Response:
    from agentctl_core.notify import send, webpush

    _only(req.json, "subscription")
    found = _field(req, "subscription", dict)
    # expirationTime is part of what a browser's subscription serialises to
    _only(found, "endpoint", "keys", "expirationTime")
    keys = _only(found.get("keys"), "p256dh", "auth")
    endpoint, p256dh, auth = found.get("endpoint"), keys.get("p256dh"), keys.get("auth")
    if not all(isinstance(v, str) for v in (endpoint, p256dh, auth)):
        raise _bad("a subscription has an endpoint and the keys p256dh and auth")
    runner = _runner(req)
    if not webpush.available():
        raise HttpError(503, "unavailable", "this server cannot send push messages")
    try:
        send.check_endpoint(endpoint, allow_loopback=send.loopback_allowed())
        webpush.check_keys(p256dh, auth)
    except ValueError as error:
        raise _bad(str(error)) from None
    device = req.actor.device
    subscription = {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}
    runner.store.subscribe(device, subscription, req.headers.get("user-agent", "")[:200])
    _audit(req, "notify/subscribe", runner.store.subscription(device).get("service"))
    return Response.json({"subscribed": True})


def unsubscribe(req: Request) -> Response:
    _only(req.json)
    store, device = _runner(req).store, req.actor.device
    old = store.subscription(device)
    store.unsubscribe(device)
    _audit(req, "notify/unsubscribe", old.get("service") if old else None)
    return Response.json({"subscribed": False})


def settings(req: Request) -> Response:
    _only(req.json, "settings")
    patch = _field(req, "settings", dict)
    return Response.json({"settings": _runner(req).store.save_settings(req.actor.device, patch)})


def mute(req: Request) -> Response:
    _only(req.json, "minutes")
    minutes = _field(req, "minutes", int)
    if not 0 <= minutes <= MUTE_MAX_MINUTES:
        raise _bad(f"minutes must be 0 to {MUTE_MAX_MINUTES}")
    until = iso(req.app.clock.now() + minutes * 60) if minutes else None
    _runner(req).store.save_settings(req.actor.device, {"muted_until": until})
    return Response.json({"muted_until": until})


def test(req: Request) -> Response:
    _only(req.json)
    return Response.json(_runner(req).test(req.actor.device))


def presence(req: Request) -> Response:
    _only(req.json, "visible")
    _runner(req).present(req.actor.device, _field(req, "visible", bool))
    return Response.json({})


def worker(req: Request) -> Response:
    """sw.js with swlogic.js in front of it, as one classic script."""
    logic = (WORKER_DIR / "swlogic.js").read_text(encoding="utf-8")
    script = re.sub(r"(?m)^export ", "", logic) + (WORKER_DIR / "sw.js").read_text("utf-8")
    script = script.replace("__BUILD__", getattr(req.app.assets, "build", ""))
    headers = {"cache-control": "no-cache", "service-worker-allowed": "/"}
    return Response(200, script.encode("utf-8"), "text/javascript", headers)


# file, sizes, type, purpose
ICONS = (
    ("favicon.svg", "any", "image/svg+xml", "any"),
    ("icons/app-192.png", "192x192", "image/png", "any"),
    ("icons/app-512.png", "512x512", "image/png", "any"),
    ("icons/app-512-maskable.png", "512x512", "image/png", "maskable"),
)


def manifest(req: Request) -> Response:
    """What a browser needs to install the page as an app."""
    url = req.app.assets.url
    body = {
        "id": "/",
        "name": "agentctl",
        "short_name": "agentctl",
        "start_url": "/app/agents?source=pwa",
        "scope": "/",
        "display": "standalone",
        # one colour for both themes: the dark background
        "background_color": "#0f1216",
        "theme_color": "#0f1216",
        "icons": [
            {"src": url(path), "sizes": sizes, "type": kind, "purpose": purpose}
            for path, sizes, kind, purpose in ICONS
        ],
    }
    return Response(200, json.dumps(body).encode("utf-8"), "application/manifest+json", {})
