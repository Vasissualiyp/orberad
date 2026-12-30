"""The request and response types every handler and pipeline stage sees."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from agentctl_core.auth.types import Device
from agentctl_core.kernel.errors import ActlError
from agentctl_core.kernel.text import safe_name
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Actor

if TYPE_CHECKING:
    from agentctl_core.web.context import AppContext

# code -> HTTP status of what the pipeline itself answers. "timeout" is 408 for a body that does
# not arrive and 504 for a backend that does not answer (TimeoutError).
ERROR_STATUS: Mapping[str, int] = MappingProxyType(
    {
        "bad_request": 400,
        "auth": 401,
        "csrf": 403,
        "viewer": 403,
        "human_only": 403,
        "denied": 403,
        "not_found": 404,
        "method_not_allowed": 405,
        "timeout": 408,
        "length_required": 411,
        "too_large": 413,
        "bad_host": 421,
        "rate": 429,
        "streams": 429,
        "headers_too_large": 431,
        "internal": 500,
        "planned": 501,
        "step_up": 403,
        "untrusted": 403,
        "funnel": 403,
        "setup": 503,
    }
)


class HttpError(ActlError):
    """Raise from a handler or a stage to answer an error."""

    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    params: Mapping[str, str]  # path parameters
    query: Mapping[str, tuple[str, ...]]
    headers: Mapping[str, str]  # lower-case names
    body: bytes  # policy.body == "bytes"/"json"
    json: Any  # parsed object when policy.body == "json", else None
    actor: Actor
    device: Device | None
    listener: str
    client: str
    origin: str  # public origin of this request
    app: AppContext  # backend, bus, points, services, config, clock, sessions, audit
    body_stream: Iterator[bytes] | None = None  # set when policy.body == "stream"
    trust: str = "none"  # trust of the listener that received the request
    client_port: int = 0  # the client's port on a direct Tailscale listener, else 0

    def arg(self, name: str, default: str | None = None) -> str | None:
        """The first value of a query parameter."""
        values = self.query.get(name)
        return values[0] if values else default

    def chunks(self) -> Iterator[bytes]:
        """policy.body == "stream": the body, bounded by max_body. It can be read once."""
        if self.body_stream is not None:
            return self.body_stream
        return iter((self.body,) if self.body else ())


@dataclass
class Response:
    """Header names are lower-case. At most one of body, chunks and aiter carries the content."""

    status: int = 200
    body: bytes = b""
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)
    chunks: Iterator[bytes] | None = None  # written from a thread
    aiter: AsyncIterator[bytes] | None = None  # written on the event loop
    cookies: list[str] = field(
        default_factory=list
    )  # Set-Cookie values (auth.sessions builders); one header line each
    # shown in the browser, not saved: only for application/pdf, image/* but SVG, text/plain,
    # under core's fixed policy for documents (11.3, stage 11)
    inline: bool = False

    @classmethod
    def json(cls, obj: Any, status: int = 200) -> Response:
        """`obj` through model.codec.to_dict."""
        text = json.dumps(to_dict(obj), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        return cls(status, text.encode("utf-8", "replace"))

    @classmethod
    def error(cls, status: int, message: str, code: str, /, **extra: Any) -> Response:
        return cls.json({**extra, "error": message, "code": code}, status)

    @classmethod
    def stream(
        cls,
        chunks: Iterator[bytes],
        *,
        content_type: str,
        size: int | None = None,
        filename: str | None = None,
    ) -> Response:
        """A download when `filename` is given."""
        headers = {}
        if size is not None:
            headers["content-length"] = str(size)
        if filename is not None:
            name = safe_name(filename)
            plain = "".join(c if " " <= c <= "~" and c not in '"\\' else "_" for c in name)
            headers["content-disposition"] = (
                f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"
            )
        return cls(200, content_type=content_type, headers=headers, chunks=chunks)

    @classmethod
    def sse(cls, aiter: AsyncIterator[bytes]) -> Response:
        headers = {"cache-control": "no-store", "x-accel-buffering": "no"}
        return cls(200, content_type="text/event-stream", headers=headers, aiter=aiter)
