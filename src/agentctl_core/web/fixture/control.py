"""The routes that drive the fixture from outside: time, reset, faults and dropped streams."""

from __future__ import annotations

import math
from typing import Any

from agentctl_core.web.fixture.plugins import JOB_SECONDS
from agentctl_core.web.http import HttpError, Request

MAX_SECONDS = 1e7


def _body(req: Request) -> dict[str, Any]:
    if not isinstance(req.json, dict):
        raise HttpError(400, "bad_request", "the body must be a JSON object")
    return req.json


def _number(body: dict[str, Any], name: str, kind: type, limit: float) -> Any:
    """A number of the body from 0 to `limit`; 0 when absent."""
    value = body.get(name, 0)
    allowed = (int,) if kind is int else (int, float)
    if (
        not isinstance(value, allowed)
        or isinstance(value, bool)
        or not math.isfinite(value)
        or not 0 <= value <= limit
    ):
        raise HttpError(400, "bad_request", f"{name} must be a number from 0 to {limit:.0f}")
    return value


def step(req: Request) -> dict[str, Any]:
    body = _body(req)
    seconds = _number(body, "seconds", float, MAX_SECONDS)
    steps = _number(body, "steps", int, 10_000)
    applied = req.app.backend.step(seconds, steps)
    return {"now": req.app.backend.now(), "applied": applied}


def reset(req: Request) -> dict[str, Any]:
    body = _body(req)
    seed = body.get("seed")
    if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool) or seed < -1):
        raise HttpError(400, "bad_request", "seed must be a number from -1 up")
    req.app.backend.reset(seed)
    return {"now": req.app.backend.now()}


def message(req: Request) -> dict[str, Any]:
    body = _body(req)
    source, to = body.get("from"), body.get("to")
    if not isinstance(source, str) or not isinstance(to, str):
        raise HttpError(400, "bad_request", "from and to are required")
    ts = req.app.backend.message(source, to)
    return {"now": req.app.backend.now(), "ts": ts}


def state(req: Request) -> dict[str, Any]:
    backend = req.app.backend
    with backend.lock:
        return {"now": backend.now(), "seed": backend.seed, "pending": len(backend.schedule)}


def host(req: Request) -> dict[str, Any]:
    body = _body(req)
    name, up = body.get("host"), body.get("up")
    if not isinstance(name, str) or not isinstance(up, bool):
        raise HttpError(400, "bad_request", "host and up are required")
    req.app.backend.hold_host(name, up)
    return {"now": req.app.backend.now(), "host": name, "up": up}


def fault(req: Request) -> dict[str, Any]:
    body = _body(req)
    method, error, count = body.get("method"), body.get("error"), body.get("count", 1)
    if not isinstance(method, str) or not isinstance(error, str):
        raise HttpError(400, "bad_request", "method and error are required")
    req.app.backend.arm(method, error, count)
    return {"armed": {"method": method, "error": error, "count": count}}


def drop_streams(req: Request) -> dict[str, int]:
    hub = req.app.hub
    return {"dropped": 0 if hub is None else hub.drop_all()}


def plugins_safe(req: Request) -> dict[str, Any]:
    """Whether the made-up server runs in safe mode."""
    on = _body(req).get("safe") is True
    req.app.services.require("core.plugins", ">=1,<2").set_safe(on)
    return {"safe": on}


def plugins_job(req: Request) -> dict[str, Any]:
    body = _body(req)
    seconds = _number(body, "seconds", float, 60) if "seconds" in body else JOB_SECONDS
    fail = body.get("fail", "")
    if not isinstance(fail, str):
        raise HttpError(400, "bad_request", "fail is an error code")
    req.app.services.require("core.plugins", ">=1,<2").set_jobs(float(seconds), fail)
    return {"seconds": seconds, "fail": fail}
