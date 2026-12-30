import asyncio
import dataclasses
import logging
from concurrent.futures import ThreadPoolExecutor

import pytest

from agentctl_core.kernel import lazy
from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.kernel.errors import (
    ActlError,
    Ambiguous,
    Conflict,
    Denied,
    NotFound,
    RateLimited,
    Refused,
    TmuxError,
)
from agentctl_core.testing.web import exchange
from agentctl_core.web.http import HttpError, Response
from agentctl_core.web.pipeline import handler, run


@pytest.mark.parametrize(
    ("error", "status", "body"),
    [
        (HttpError(418, "tea", "no coffee", pot=1), 418, {"code": "tea", "pot": 1}),
        (Refused("stale", "moved on", state="done"), 409, {"code": "stale", "state": "done"}),
        (Refused("dead", "gone"), 409, {"code": "dead"}),
        (Refused("nobody-knows", "x"), 400, {"code": "nobody-knows"}),
        (Ambiguous("two", ("a", "b")), 409, {"code": "ambiguous", "candidates": ["a", "b"]}),
        (NotFound("no agent"), 404, {"code": "not_found"}),
        (Conflict(7), 409, {"code": "conflict", "current": 7}),
        (RateLimited(3), 429, {"code": "rate"}),
        (Denied("secret_reason"), 403, {"code": "denied", "error": "not allowed"}),
        (NotImplementedError("planned: groups"), 501, {"code": "planned"}),
        (TimeoutError(), 504, {"code": "timeout"}),
    ],
)
def test_exceptions_become_answers(error: Exception, status: int, body: dict) -> None:
    response = handler.failure(exchange(), error)
    assert response.status == status
    found = __import__("json").loads(response.body)
    assert body.items() <= found.items()
    assert "secret_reason" not in str(found)
    if status == 429:
        assert response.headers["retry-after"] == "3"


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("secret-xyz"),
        NotImplementedError("secret-xyz"),
        ActlError("secret-xyz"),
        TmuxError("secret-xyz"),
        KeyError("secret-xyz"),
    ],
)
def test_the_rest_is_an_internal_error_with_an_id_in_the_log(error, caplog) -> None:
    with caplog.at_level(logging.ERROR, logger="actl"):
        response = handler.failure(exchange(), error)
    found = __import__("json").loads(response.body)
    assert response.status == 500
    assert set(found) == {"error", "code", "id"}
    assert (found["error"], found["code"], len(found["id"])) == ("internal error", "internal", 8)
    assert found["id"] in caplog.text


def _run(function, *, policy: Policy | None = None, **fields) -> Response:
    ex = exchange(policy=policy)
    ex.match = run.Match(Route("GET", "/api/thing", function, policy or Policy()))
    object.__setattr__(ex.scope.shared, "executor", ThreadPoolExecutor(1))
    for name, value in fields.items():
        setattr(ex, name, value)
    return asyncio.run(handler.stage(ex))


@dataclasses.dataclass
class _Thing:
    a: int


@pytest.mark.parametrize(
    ("result", "status", "body"),
    [
        ({"a": 1}, 200, b'{"a":1}'),
        ([1, 2], 200, b"[1,2]"),
        (_Thing(2), 200, b'{"a":2}'),
        (None, 204, b""),
        (Response(201, b"x"), 201, b"x"),
    ],
)
def test_what_a_handler_returns(result, status: int, body: bytes) -> None:
    response = _run(lambda req: result)
    assert (response.status, response.body) == (status, body)


def test_the_request_is_built_from_the_exchange() -> None:
    seen = []
    _run(seen.append, client="127.0.0.1", listener="l", origin="http://x", data=b"b", json={"k": 1})
    req = seen[0]
    assert (req.client, req.listener, req.origin, req.body, req.json) == (
        "127.0.0.1",
        "l",
        "http://x",
        b"b",
        {"k": 1},
    )


async def _later(req):
    return {"a": 1}


def test_an_async_handler_is_awaited_even_behind_a_plain_function() -> None:
    behind = lazy.lazy(f"{__name__}:_later")
    assert _run(behind).body == b'{"a":1}'
    assert _run(behind, policy=Policy(stream=True)).body == b'{"a":1}'


def test_a_refused_stream_does_not_keep_a_slot() -> None:
    def fail(req):
        raise NotFound("no")

    ex = exchange(policy=Policy(stream=True))
    ex.match = run.Match(Route("GET", "/api/thing", fail, Policy(stream=True)))
    with pytest.raises(NotFound):
        asyncio.run(handler.stage(ex))
    assert ex.scope.shared.streams.open(ex.client) == 0
