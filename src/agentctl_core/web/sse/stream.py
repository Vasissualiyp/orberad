"""One open event stream: its queue on the event loop, and the iterator that writes it out."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable

from agentctl_core.web.sse import frames

QUEUE = 256


class Stream:
    """`push` and `finish` may be called from any thread; everything else runs on the loop."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        device: str,
        tab: str,
        every: bool,
        on_end: Callable[[Stream], None],
    ) -> None:
        self.loop, self.device, self.tab, self.every = loop, device, tab, every
        self.watched: tuple[str, ...] = ()
        self.role = "viewer"  # the device's, set when the stream opens
        self.live = False  # frames are delivered only once the opening is built
        self._on_end = on_end
        self._queue: asyncio.Queue[str | None] = asyncio.Queue(QUEUE)
        self._done = False

    def push(self, text: str | None) -> None:
        """Queue a frame; None ends the stream after what is queued."""
        try:
            self.loop.call_soon_threadsafe(self._put, text)
        except RuntimeError:  # the loop is closed
            self._on_end(self)

    def finish(self) -> None:
        self.push(None)

    def _put(self, text: str | None) -> None:
        if self._done:
            return
        self._done = text is None
        if not self._queue.full():
            self._queue.put_nowait(text)
            return
        # The reader cannot keep up: drop what waits, say so, and let it start over.
        self._done = True
        while not self._queue.empty():
            self._queue.get_nowait()
        if text is not None:
            notice = {"level": "warn", "text": "too slow"}
            self._queue.put_nowait(frames.frame("notice", notice))
        self._queue.put_nowait(None)
        self._on_end(self)

    def body(
        self, opening: list[str], *, every_s: float, valid: Callable[[], bool]
    ) -> AsyncIterator[bytes]:
        """The bytes of the response. `valid` says whether the session still holds."""
        return _Body(self, self._write(opening, every_s, valid))

    def end(self) -> None:
        self._done = True
        self._on_end(self)

    async def _write(
        self, opening: list[str], every_s: float, valid: Callable[[], bool]
    ) -> AsyncIterator[bytes]:
        try:
            yield frames.RETRY.encode()
            for text in opening:
                yield text.encode("utf-8", "replace")
            check = self.loop.time() + every_s
            while True:
                try:
                    wait = max(0.0, check - self.loop.time())
                    text = await asyncio.wait_for(self._queue.get(), wait)
                except TimeoutError:
                    if not valid():
                        gone = {"id": self.device, "revoked": True}
                        yield frames.frame("device", gone).encode()
                        return
                    check = self.loop.time() + every_s
                    yield frames.KEEPALIVE.encode()
                    continue
                if text is None:
                    return
                yield text.encode("utf-8", "replace")
        finally:
            self.end()


class _Body:
    """Frees the stream's place also when it is closed before the first byte was asked for."""

    def __init__(self, stream: Stream, inner: AsyncIterator[bytes]) -> None:
        self._stream, self._inner = stream, inner

    def __aiter__(self) -> _Body:
        return self

    async def __anext__(self) -> bytes:
        return await anext(self._inner)

    async def aclose(self) -> None:
        self._stream.end()
        await self._inner.aclose()
