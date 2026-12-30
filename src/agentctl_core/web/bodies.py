"""Reading a request body: with a timeout for every part, whole or as a bounded stream."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import threading
from collections.abc import Awaitable, Callable, Iterator, Mapping
from typing import Any

from agentctl_core.web.http import HttpError

Receive = Callable[[], Awaitable[Mapping[str, Any]]]
POLL = 0.1  # how often a waiting handler thread looks whether the server is stopping


class BodyReader:
    """The body of one request. It can be read once, whole or part by part."""

    def __init__(self, receive: Receive, *, limit: int, timeout: float) -> None:
        self._receive, self._limit, self._timeout = receive, limit, timeout
        self._size = 0
        self.done = False

    async def chunk(self) -> bytes:
        """The next part; b"" when the body has ended."""
        while not self.done:
            try:
                message = await asyncio.wait_for(self._receive(), self._timeout)
            except TimeoutError:
                raise HttpError(408, "timeout", "the body did not arrive in time") from None
            if message["type"] == "http.disconnect":
                raise HttpError(400, "bad_request", "the client went away")
            data = message.get("body", b"")
            self.done = not message.get("more_body", False)
            self._size += len(data)
            if self._size > self._limit:
                raise HttpError(413, "too_large", "the body is too large")
            if data:
                return data
        return b""

    async def read(self) -> bytes:
        parts = []
        while part := await self.chunk():
            parts.append(part)
        return b"".join(parts)

    def iterate(self, loop: asyncio.AbstractEventLoop, closing: threading.Event) -> Iterator[bytes]:
        """The parts, for a handler thread. A part is taken from the connection only when the
        handler asks for it, so a slow handler holds the sender back."""
        while True:
            future = asyncio.run_coroutine_threadsafe(self.chunk(), loop)
            while True:
                try:
                    part = future.result(POLL)
                    break
                except concurrent.futures.TimeoutError:
                    if future.done():  # the body timeout itself
                        part = future.result()
                        break
                    if closing.is_set():
                        future.cancel()
                        raise HttpError(408, "timeout", "the server is stopping") from None
            if not part:
                return
            yield part


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def parse_object(data: bytes) -> dict[str, Any]:
    """A JSON object, or 400."""
    try:
        found = json.loads(data.decode("utf-8"), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise HttpError(400, "bad_request", "the body is not valid JSON") from None
    if not isinstance(found, dict):
        raise HttpError(400, "bad_request", "the body must be a JSON object")
    return found
