"""The ASGI adapter: route table, headers in, Response out. The only module that speaks ASGI."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote_to_bytes

from agentctl_core.kernel.contrib import Route
from agentctl_core.web import bodies
from agentctl_core.web.http import Response
from agentctl_core.web.pipeline import run as pipeline

if TYPE_CHECKING:
    from agentctl_core.web.context import AppContext

LITERAL, NAME, REF, REST = range(4)  # also their precedence
DEFAULT_LIMIT = 1_048_576
# uvicorn adds these to every answer itself (see listeners.py).
BY_SERVER = ("x-content-type-options", "referrer-policy")


def normalise(raw: bytes) -> str:
    """The path, percent-decoded once; "" when it is not one this server serves."""
    try:
        path = unquote_to_bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        return ""
    if not path.startswith("/") or "//" in path or "\\" in path:
        return ""
    if any(c < " " or c == "\x7f" for c in path) or ".." in path.split("/"):
        return ""
    return path


def _segments(path: str) -> list[str]:
    return path[1:].split("/") if path != "/" else []


def _compile(path: str) -> list[tuple[int, str]]:
    out = []
    for part in _segments(path):
        if not (part.startswith("{") and part.endswith("}")):
            out.append((LITERAL, part))
        elif part.endswith("...}"):
            out.append((REST, part[1:-4]))
        elif part == "{ref}":
            out.append((REF, "ref"))
        else:
            out.append((NAME, part[1:-1]))
    return out


def _match(pattern: list[tuple[int, str]], parts: list[str]) -> Any:
    """Every way `parts` fit: (rank of each path segment, parameters)."""
    if not pattern:
        if not parts:
            yield (), {}
        return
    kind, value = pattern[0]
    if kind == REST:
        rest = "/".join(parts)
        if rest and len(pattern) == 1:
            yield (REST,) * len(parts), {value: rest}
        return
    widths = (1, 2) if kind == REF else (1,)
    for width in widths:
        taken = parts[:width]
        if len(taken) < width or (kind == LITERAL and taken[0] != value):
            continue
        if kind != LITERAL and not all(taken):
            continue
        own = {} if kind == LITERAL else {value: "/".join(taken)}
        for rank, params in _match(pattern[1:], parts[width:]):
            yield (kind,) * width + rank, {**own, **params}


class RouteTable:
    """Segment by segment a literal beats {name}, which beats {ref}, which beats {path...}."""

    def __init__(self, routes: Sequence[Route]) -> None:
        self._routes = [(route, _compile(route.path)) for route in routes]

    def match(self, method: str, path: str) -> pipeline.Match:
        if not path:
            return pipeline.Match(status=404)
        parts = _segments(path)
        found = [
            (rank, route, params)
            for route, pattern in self._routes
            for rank, params in _match(pattern, parts)
        ]
        if not found:
            return pipeline.Match(status=404)
        best = min(rank for rank, _, _ in found)
        same = [(route, params) for rank, route, params in found if rank == best]
        for route, params in same:
            if route.method == method:
                return pipeline.Match(route, params)
        allow = tuple(sorted({route.method for route, _ in same}))
        return pipeline.Match(status=405, allow=allow)


def read_headers(
    raw: Sequence[tuple[bytes, bytes]],
) -> tuple[dict[str, str], int, int, frozenset[str]]:
    """(lower-case headers with duplicates joined, how many lines, their bytes on the wire, the
    names sent more than once, with _ as - and without cookie)."""
    joined: dict[str, str] = {}
    seen: set[str] = set()
    repeated: set[str] = set()
    size = 0
    for name, value in raw:
        size += len(name) + len(value) + 4
        key = name.decode("latin-1").lower()
        text = value.decode("latin-1")
        plain = key.replace("_", "-")
        if plain in seen and plain != "cookie":
            repeated.add(plain)
        seen.add(plain)
        if key in joined:
            text = joined[key] + ("; " if key == "cookie" else ", ") + text
        joined[key] = text
    return joined, len(raw), size, frozenset(repeated)


def _wire_headers(response: Response, length: int | None) -> list[tuple[bytes, bytes]]:
    headers = dict(response.headers)
    if response.content_type and response.status not in (204, 304):
        headers["content-type"] = response.content_type
    if length is not None and response.status not in (204, 304):
        headers["content-length"] = str(length)
    headers.pop("set-cookie", None)  # cookies go out only through Response.cookies
    out = []
    for name, value in [*headers.items(), *(("set-cookie", c) for c in response.cookies)]:
        if name in BY_SERVER or any(c in value for c in "\r\n\0"):
            continue
        out.append((name.encode("latin-1"), value.encode("latin-1", "replace")))
    return out


class App:
    """The ASGI application of one listener."""

    def __init__(
        self,
        table: RouteTable,
        context: AppContext,
        listener: pipeline.Listener,
        shared: pipeline.Shared,
    ) -> None:
        self.table, self.context, self.listener, self.shared = table, context, listener, shared

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        headers, count, size, repeated = read_headers(scope["headers"])
        path = normalise(scope.get("raw_path") or scope["path"].encode())
        peer = scope.get("client")
        credentials = scope.get("actl.peer")  # SO_PEERCRED, read by the listener's protocol
        info = pipeline.Scope(
            method=scope["method"],
            path=path,
            query=scope.get("query_string", b"").decode("latin-1"),
            headers=headers,
            header_count=count,
            header_bytes=size,
            peer=peer[0] if peer else "unix",
            listener=self.listener,
            shared=self.shared,
            repeated=repeated,
            peer_uid=credentials["uid"] if credentials else None,
            peer_port=peer[1] if peer else 0,
        )
        match = self.table.match(info.method, path)
        limit = match.route.policy.max_body if match.route else DEFAULT_LIMIT
        body = bodies.BodyReader(receive, limit=limit, timeout=self.shared.body_timeout)
        response = await pipeline.run(info, match, body, self.context)
        await self._write(response, receive, send)

    async def _write(self, response: Response, receive: Any, send: Any) -> None:
        streamed = response.aiter is not None or response.chunks is not None
        length = None if streamed else len(response.body)
        start = {
            "type": "http.response.start",
            "status": response.status,
            "headers": _wire_headers(response, length),
        }
        if not streamed:
            await send(start)
            await send({"type": "http.response.body", "body": response.body})
            return
        chunks = response.aiter if response.aiter is not None else self._threaded(response.chunks)
        try:
            await send(start)
            if await self._stream(chunks, receive, send):
                await send({"type": "http.response.body", "body": b""})
        finally:
            close = getattr(chunks, "aclose", None)
            if close is not None:
                await close()

    async def _threaded(self, chunks: Any) -> AsyncIterator[bytes]:
        """A sync iterator, each step of it in the thread pool."""
        loop = asyncio.get_running_loop()
        done = object()
        try:
            while True:
                part = await loop.run_in_executor(self.shared.executor, next, chunks, done)
                if part is done:
                    return
                yield part
        finally:
            close = getattr(chunks, "close", None)
            if close is not None:
                with contextlib.suppress(ValueError):  # a step still runs in its thread
                    close()

    async def _stream(self, chunks: AsyncIterator[bytes], receive: Any, send: Any) -> bool:
        """Send the parts until the end, the client leaving or the server stopping. False when
        the source failed: the answer must then stay unfinished."""

        async def pump() -> None:
            async for part in chunks:
                await send({"type": "http.response.body", "body": part, "more_body": True})

        async def gone() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        writer = asyncio.create_task(pump())
        watcher = asyncio.create_task(gone())
        self.shared.pumps.add(writer)
        try:
            if self.shared.closing.is_set():
                writer.cancel()
            done, _ = await asyncio.wait({writer, watcher}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.shared.pumps.discard(writer)
            for task in (writer, watcher):
                task.cancel()
            await asyncio.gather(writer, watcher, return_exceptions=True)
        if writer in done and not writer.cancelled() and (error := writer.exception()):
            # Logged here, where the message is redacted. Returning without the end of the body
            # makes uvicorn close the connection, so the client sees a broken answer.
            self.context.log.error("a streamed answer failed", exc_info=error)
            return False
        return True
