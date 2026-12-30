"""Stage 9: run the route's handler, and turn what it returns or raises into a Response.

Handlers run in the thread pool; the handler of a stream route runs on the event loop.
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import secrets
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

from agentctl_core.auth import client_key
from agentctl_core.kernel.errors import (
    REFUSED_CODES,
    ActlError,
    Ambiguous,
    Conflict,
    Denied,
    NotFound,
    RateLimited,
    Refused,
)
from agentctl_core.web.http import HttpError, Request, Response

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Exchange

PLANNED = "planned:"


def request(ex: Exchange) -> Request:
    query = parse_qs(ex.scope.query, keep_blank_values=True, errors="replace")
    return Request(
        method=ex.method,
        path=ex.scope.path,
        params=MappingProxyType(dict(ex.match.params)),
        query=MappingProxyType({k: tuple(v) for k, v in query.items()}),
        headers=MappingProxyType(dict(ex.headers)),
        body=ex.data,
        json=ex.json,
        actor=ex.actor,
        device=ex.device,
        listener=ex.listener,
        client=ex.client,
        origin=ex.origin,
        app=ex.app,
        body_stream=ex.stream,
        trust=ex.trust,
        client_port=ex.client_port,
    )


def _response(result: Any) -> Response:
    if isinstance(result, Response):
        return result
    if result is None:
        return Response(204, content_type="")
    if isinstance(result, (dict, list, tuple)) or dataclasses.is_dataclass(result):
        return Response.json(result)
    raise TypeError(f"a handler returned {type(result).__name__}")


async def stage(ex: Exchange) -> Response:
    route, shared = ex.route, ex.scope.shared
    req = request(ex)
    if not route.policy.stream:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(shared.executor, route.handler, req)
        if inspect.isawaitable(result):
            result = await result
        return _response(result)
    key = ex.device.id if ex.device else client_key(ex.client)
    if not shared.streams.acquire(key):
        return Response.error(429, "too many open streams", "streams")
    held = False
    try:
        result = route.handler(req)
        if inspect.isawaitable(result):
            result = await result
        response = _response(result)
        if response.aiter is not None:
            response.aiter = shared.streams.hold(key, response.aiter)
            held = True
        return response
    finally:
        if not held:
            shared.streams.release(key)


def failure(ex: Exchange, error: BaseException) -> Response:
    """The answer for an exception. Only messages written for people reach the client."""
    if isinstance(error, HttpError):
        return Response.error(error.status, error.message, error.code, **error.extra)
    if isinstance(error, Refused):
        status, text = REFUSED_CODES.get(error.code, (400, 3))[0], error.text
        if error.code == "host_down" and ex.actor.role != "owner":  # it may hold what ssh printed
            text = f"{error.extra.get('host') or 'the machine'} does not answer"
        return Response.error(status, text, error.code, **error.extra)
    if isinstance(error, Ambiguous):
        return Response.error(409, str(error), error.code, candidates=list(error.candidates))
    if isinstance(error, NotFound):
        return Response.error(404, str(error), error.code)
    if isinstance(error, Conflict):
        return Response.error(409, str(error), error.code, current=error.current)
    if isinstance(error, RateLimited):
        response = Response.error(429, str(error), error.code)
        response.headers["retry-after"] = str(error.retry_after)
        return response
    if isinstance(error, Denied):
        return Response.error(403, "not allowed", "denied")
    if isinstance(error, NotImplementedError) and str(error).startswith(PLANNED):
        return Response.error(501, str(error), "planned")
    if isinstance(error, TimeoutError):
        return Response.error(504, "no answer in time", "timeout")
    return internal(ex, error)


def internal(ex: Exchange, error: BaseException) -> Response:
    ident = secrets.token_hex(4)
    ex.app.log.error(
        "internal error %s on %s %s", ident, ex.method, ex.scope.path[:200], exc_info=error
    )
    code = error.code if isinstance(error, ActlError) else "internal"
    ex.app.log.debug("error %s has code %s", ident, code)
    return Response.error(500, "internal error", "internal", id=ident)
