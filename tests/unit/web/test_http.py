from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import unquote

import pytest

from agentctl_core.kernel.errors import ActlError
from agentctl_core.model.types import Actor, HostRef
from agentctl_core.web.http import ERROR_STATUS, HttpError, Request, Response


def request(**changes: Any) -> Request:
    fields: dict[str, Any] = {
        "method": "GET",
        "path": "/api/x",
        "params": {},
        "query": {},
        "headers": {},
        "body": b"",
        "json": None,
        "actor": Actor(surface="web"),
        "device": None,
        "listener": "local",
        "client": "127.0.0.1",
        "origin": "http://127.0.0.1:1",
        "app": None,
    }
    return Request(**(fields | changes))


def test_arg_gives_the_first_value() -> None:
    req = request(query={"a": ("1", "2"), "empty": ()})
    assert req.arg("a") == "1"
    assert req.arg("empty", "d") == "d"
    assert req.arg("none") is None
    assert req.arg("none", "d") == "d"


def test_chunks_gives_the_stream_or_the_body() -> None:
    assert list(request().chunks()) == []
    assert list(request(body=b"ab").chunks()) == [b"ab"]
    assert list(request(body_stream=iter([b"a", b"b"])).chunks()) == [b"a", b"b"]


def test_json_goes_through_the_codec() -> None:
    res = Response.json({"host": HostRef(name="box1"), "tags": ("a", "é")})
    assert res.status == 200 and res.content_type == "application/json"
    body = json.loads(res.body)
    assert body["host"]["name"] == "box1" and body["tags"] == ["a", "é"]
    assert Response.json([1], 201).status == 201


def test_json_replaces_what_is_not_utf8_and_refuses_nan() -> None:
    assert json.loads(Response.json({"a": "x\ud800y"}).body) == {"a": "x?y"}
    with pytest.raises(ValueError):
        Response.json({"a": float("nan")})


def test_error_shape() -> None:
    res = Response.error(409, "moved on", "stale", state="done", error="not this", code_2=1)
    assert res.status == 409
    assert json.loads(res.body) == {
        "error": "moved on",
        "code": "stale",
        "state": "done",
        "code_2": 1,
    }


def test_http_error_carries_its_answer() -> None:
    error = HttpError(400, "bad_request", "text is missing", field="text")
    assert isinstance(error, ActlError)
    assert (error.status, error.code, str(error)) == (400, "bad_request", "text is missing")
    assert error.extra == {"field": "text"}


def test_error_statuses() -> None:
    assert ERROR_STATUS["bad_host"] == 421 and ERROR_STATUS["headers_too_large"] == 431
    assert ERROR_STATUS["rate"] == ERROR_STATUS["streams"] == 429
    assert all(400 <= status <= 504 for status in ERROR_STATUS.values())
    with pytest.raises(TypeError):
        ERROR_STATUS["auth"] = 200  # type: ignore[index]


def test_stream() -> None:
    res = Response.stream(iter([b"x"]), content_type="text/plain")
    assert res.headers == {} and list(res.chunks or ()) == [b"x"] and res.aiter is None
    res = Response.stream(iter([]), content_type="application/gzip", size=0, filename="a.tar.gz")
    assert res.headers["content-length"] == "0"
    assert res.headers["content-disposition"].startswith('attachment; filename="a.tar.gz"')


@pytest.mark.parametrize("name", ['a"b\\c.txt', "a\r\nSet-Cookie: x", "résumé 1.pdf", "../../etc"])
def test_a_download_name_cannot_break_the_header(name: str) -> None:
    value = Response.stream(iter([]), content_type="a/b", filename=name).headers[
        "content-disposition"
    ]
    assert value.isascii() and "\r" not in value and "\n" not in value
    assert value.count('"') == 2 and "\\" not in value
    encoded = value.split("filename*=UTF-8''")[1]
    assert "/" not in unquote(encoded)


def test_sse() -> None:
    async def frames() -> AsyncIterator[bytes]:
        yield b"data: {}\n\n"

    async def read(res: Response) -> list[bytes]:
        assert res.aiter is not None
        return [chunk async for chunk in res.aiter]

    res = Response.sse(frames())
    assert res.content_type == "text/event-stream" and res.chunks is None and res.body == b""
    assert res.headers == {"cache-control": "no-store", "x-accel-buffering": "no"}
    assert asyncio.run(read(res)) == [b"data: {}\n\n"]


def test_headers_are_not_shared_between_responses() -> None:
    first = Response()
    first.headers["a"] = "b"
    assert Response().headers == {}
