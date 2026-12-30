import asyncio
import threading

import pytest

from agentctl_core.web import bodies
from agentctl_core.web.http import HttpError


def _reader(*messages: dict, limit: int = 100, timeout: float = 1.0) -> bodies.BodyReader:
    waiting = list(messages)

    async def receive():
        if not waiting:
            await asyncio.sleep(60)
        return waiting.pop(0)

    return bodies.BodyReader(receive, limit=limit, timeout=timeout)


def _part(body: bytes, more: bool = False) -> dict:
    return {"type": "http.request", "body": body, "more_body": more}


def test_parts_are_joined() -> None:
    reader = _reader(_part(b"ab", True), _part(b"", True), _part(b"c"))
    assert asyncio.run(reader.read()) == b"abc"


@pytest.mark.parametrize(
    ("messages", "status"),
    [
        ((_part(b"a", True),), 408),
        (({"type": "http.disconnect"},), 400),
        ((_part(b"x" * 11),), 413),
    ],
)
def test_failures(messages: tuple, status: int) -> None:
    reader = _reader(*messages, limit=10, timeout=0.05)
    with pytest.raises(HttpError) as caught:
        asyncio.run(reader.read())
    assert caught.value.status == status


def test_a_stream_is_pulled_part_by_part_from_a_thread() -> None:
    taken = []

    async def main() -> None:
        parts = [_part(b"a", True), _part(b"b", True), _part(b"c")]

        async def receive():
            taken.append(len(taken))
            return parts.pop(0)

        reader = bodies.BodyReader(receive, limit=10, timeout=1)
        loop = asyncio.get_running_loop()
        stream = reader.iterate(loop, threading.Event())
        assert await loop.run_in_executor(None, next, stream) == b"a"
        assert len(taken) == 1  # nothing is read ahead
        assert await loop.run_in_executor(None, list, stream) == [b"b", b"c"]

    asyncio.run(main())


@pytest.mark.parametrize("closing", [False, True])
def test_a_waiting_stream_ends_at_the_timeout_or_when_the_server_stops(closing: bool) -> None:
    async def main() -> None:
        event = threading.Event()
        if closing:
            event.set()
        reader = _reader(timeout=60 if closing else 0.05)
        loop = asyncio.get_running_loop()
        with pytest.raises(HttpError) as caught:
            await loop.run_in_executor(None, next, reader.iterate(loop, event))
        assert caught.value.status == 408

    asyncio.run(main())


@pytest.mark.parametrize(
    "data", [b"", b"[1]", b'"a"', b"{", b"\xff", b'{"a": NaN}', b'{"a":' * 100000]
)
def test_only_a_json_object(data: bytes) -> None:
    with pytest.raises(HttpError) as caught:
        bodies.parse_object(data)
    assert caught.value.status == 400


def test_a_json_object() -> None:
    assert bodies.parse_object('{"é": 1}'.encode()) == {"é": 1}
