import asyncio

import pytest

from agentctl_core.kernel.contrib import Policy
from agentctl_core.testing.web import exchange
from agentctl_core.web.pipeline import limits


def _status(ex):
    response = limits.stage(ex)
    return None if response is None else response.status


def test_header_count_and_size() -> None:
    ex = exchange()
    object.__setattr__(ex.scope, "header_count", 101)
    assert _status(ex) == 431
    ex = exchange()
    object.__setattr__(ex.scope, "header_bytes", 16 * 1024 + 1)
    assert _status(ex) == 431
    object.__setattr__(ex.scope, "header_bytes", 16 * 1024)
    object.__setattr__(ex.scope, "header_count", 100)
    assert _status(ex) is None


def test_a_body_needs_a_length() -> None:
    assert _status(exchange("POST")) == 411
    assert _status(exchange("PUT")) == 411
    assert _status(exchange("DELETE")) is None
    assert _status(exchange("POST", policy=Policy(body="none"))) is None
    assert _status(exchange("POST", headers={"transfer-encoding": "chunked"})) == 411
    assert _status(exchange("GET", headers={"transfer-encoding": "chunked"})) == 411


@pytest.mark.parametrize(("length", "status"), [("10", None), ("11", 413), ("9x", 400)])
def test_the_policy_bounds_the_body(length: str, status: int | None) -> None:
    ex = exchange("POST", policy=Policy(max_body=10), headers={"content-length": length})
    assert _status(ex) == status


def test_stream_slots_per_key_and_in_all() -> None:
    slots = limits.StreamSlots(per_key=2, total=3)
    assert slots.acquire("a") and slots.acquire("a")
    assert not slots.acquire("a")
    assert slots.acquire("b")
    assert not slots.acquire("c")
    slots.release("a")
    assert slots.acquire("c")


def test_the_default_limits() -> None:
    slots = limits.StreamSlots()
    assert all(slots.acquire("a") for _ in range(8))
    assert not slots.acquire("a")
    assert sum(slots.acquire(f"d{n}") for n in range(100)) == 56


@pytest.mark.parametrize("how", ["end", "close unstarted", "close started"])
def test_a_held_stream_gives_its_slot_back_once(how: str) -> None:
    slots = limits.StreamSlots()
    closed = []

    async def body():
        try:
            yield b"a"
        finally:
            closed.append(True)

    async def main() -> None:
        assert slots.acquire("k") and slots.acquire("k")
        held = slots.hold("k", body())
        if how == "end":
            assert [part async for part in held] == [b"a"]
        elif how == "close started":
            assert await held.__anext__() == b"a"
        await held.aclose()
        await held.aclose()

    asyncio.run(main())
    assert slots.open("k") == 1
