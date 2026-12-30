"""Stage 4: sizes. Too many headers, a body without a length or a body that is too large are
refused before a byte of the body is read. Open streams are counted here too."""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any

from agentctl_core.web.http import Response

if TYPE_CHECKING:
    from agentctl_core.web.pipeline.run import Exchange

MAX_HEADERS = 100
MAX_HEADER_BYTES = 16 * 1024
STREAMS_PER_KEY = 8
STREAMS_TOTAL = 64
NEEDS_LENGTH = ("POST", "PUT")


def stage(ex: Exchange) -> Response | None:
    scope = ex.scope
    if scope.header_count > MAX_HEADERS or scope.header_bytes > MAX_HEADER_BYTES:
        return Response.error(431, "the request headers are too large", "headers_too_large")
    if "transfer-encoding" in ex.headers:
        return Response.error(411, "send the body with a Content-Length", "length_required")
    if ex.match.route is None:
        return None
    policy = ex.route.policy
    length = ex.headers.get("content-length")
    if length is None:
        if ex.method in NEEDS_LENGTH and policy.body != "none":
            return Response.error(411, "a Content-Length is required", "length_required")
        return None
    if not length.isascii() or not length.isdigit():
        return Response.error(400, "bad Content-Length", "bad_request")
    if int(length) > policy.max_body:
        return Response.error(413, "the body is too large", "too_large", max=policy.max_body)
    return None


class _Counted:
    """A stream that gives its slot back when it ends or is closed, started or not."""

    def __init__(self, inner: AsyncIterator[bytes], release: Callable[[], None]) -> None:
        self._inner, self._release, self._released = inner, release, False

    def __aiter__(self) -> _Counted:
        return self

    async def __anext__(self) -> bytes:
        try:
            return await self._inner.__anext__()
        except BaseException:
            self._done()
            raise

    async def aclose(self) -> None:
        try:
            close: Any = getattr(self._inner, "aclose", None)
            if close is not None:
                await close()
        finally:
            self._done()

    def _done(self) -> None:
        if not self._released:
            self._released = True
            self._release()


class StreamSlots:
    """At most 8 open streams per device (or client address) and 64 in all."""

    def __init__(self, per_key: int = STREAMS_PER_KEY, total: int = STREAMS_TOTAL) -> None:
        self._per_key, self._total = per_key, total
        self._lock = threading.Lock()
        self._open: dict[str, int] = {}

    def acquire(self, key: str) -> bool:
        with self._lock:
            if self._open.get(key, 0) >= self._per_key or sum(self._open.values()) >= self._total:
                return False
            self._open[key] = self._open.get(key, 0) + 1
            return True

    def release(self, key: str) -> None:
        with self._lock:
            left = self._open.get(key, 0) - 1
            if left > 0:
                self._open[key] = left
            else:
                self._open.pop(key, None)

    def open(self, key: str) -> int:
        with self._lock:
            return self._open.get(key, 0)

    def hold(self, key: str, inner: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        """`inner` with an acquired slot of `key` released when it ends."""
        return _Counted(inner, lambda: self.release(key))
