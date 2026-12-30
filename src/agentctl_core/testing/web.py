"""Web test helpers: a server process, a server in a thread, a paired HTTP client, raw sockets."""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import json
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from agentctl_core.auth import csrf
from agentctl_core.auth.pairing import link
from agentctl_core.auth.sessions import SessionStore, cookie_name
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import require_home

START_TIMEOUT = 20.0
SESSION_COOKIE = re.compile(r"(?:__Host-)?actl_[0-9a-f]+=[^;]+")


def free_port() -> int:  # released at once: a server may still lose the race for it
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@dataclass
class Reply:
    status: int
    headers: dict[str, str]  # lower-case names
    body: bytes
    cookies: list[str] = field(default_factory=list)  # every Set-Cookie line

    def json(self) -> Any:
        return json.loads(self.body)


class HttpSession:
    """One browser-like client: it keeps the cookie and sends Origin and the CSRF token."""

    def __init__(self, url: str) -> None:
        parts = urlsplit(url)
        self.host, self.port = parts.hostname or "127.0.0.1", parts.port or 80
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.cookie = ""
        self.token = ""

    def headers(self) -> dict[str, str]:
        out = {"origin": self.origin}
        if self.cookie:
            out["cookie"] = self.cookie
            out[csrf.HEADER] = csrf.token_for(self.token)
        return out

    def raw(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        *,
        timeout: float = 10.0,
    ) -> Reply:
        """Send exactly `headers` (plus Host and Content-Length)."""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            connection.request(method, path, body=body, headers=dict(headers or {}))
            found = connection.getresponse()
            headers = {k.lower(): v for k, v in found.getheaders()}
            cookies = found.headers.get_all("set-cookie") or []
            return Reply(found.status, headers, found.read(), cookies)
        finally:
            connection.close()

    def get(self, path: str, headers: Mapping[str, str] | None = None) -> Reply:
        sent = self.headers()
        del sent["origin"]
        return self.raw("GET", path, headers={**sent, **(headers or {})})

    def post(self, path: str, body: Any = None, headers: Mapping[str, str] | None = None) -> Reply:
        data = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
        sent = {**self.headers(), "content-type": "application/json", **(headers or {})}
        return self.raw("POST", path, data, sent)

    def stream(self, path: str, *, timeout: float = 10.0) -> Any:
        """An open response of a long-lived GET; the caller closes its `connection`."""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        sent = self.headers()
        del sent["origin"]
        connection.request("GET", path, headers=sent)
        response = connection.getresponse()
        response.connection = connection  # type: ignore[attr-defined]
        return response


def pair(url: str, pairing_link: str) -> HttpSession:
    """Redeem the code of a pairing link over HTTP."""
    session = HttpSession(url)
    code = pairing_link.partition("#pair=")[2]
    found = session.post("/login/pair", {"code": code, "name": "test"})
    if found.status != 200:
        raise AssertionError(f"pairing failed: {found.status} {found.body!r}")
    lines = (line.partition(";")[0] for line in found.cookies)
    cookie = next((c for c in lines if SESSION_COOKIE.fullmatch(c)), "")
    if not cookie:
        raise AssertionError(f"pairing set no session cookie: {found.cookies!r}")
    session.cookie, session.token = cookie, cookie.partition("=")[2]
    return session


def raw_http(port: int, data: bytes, timeout: float = 5.0) -> bytes:
    """Send bytes as they are and return everything received until the server closes."""
    received = b""
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            sock.sendall(data)
        while True:
            try:
                part = sock.recv(65536)
            except (TimeoutError, ConnectionResetError):
                break
            if not part:
                break
            received += part
    return received


# The tests may run inside an agent, which gets no pairing code: they stand in for the person.
PERSON = (
    "import sys\n"
    "from agentctl_core.agents import rails\n"
    "rails._under_harness = lambda pid, proc: False\n"
    "from agentctl_core.entry import main\n"
    "sys.exit(main(sys.argv[1:]))\n"
)


class ServerProcess:
    """`actl web serve --json` as a real process. Its environment must set ACTL_HOME.

    A `--fixture` server gets `--hostile` too, so that tests meet the texts that try to break a
    page; `clean=True` serves the ordinary ones."""

    def __init__(
        self,
        *args: str,
        env: Mapping[str, str] | None = None,
        port: int | None = None,
        wait: bool = True,
        clean: bool = False,
    ) -> None:
        if "--fixture" in args and "--hostile" not in args and not clean:
            args = (*args, "--hostile")
        environment = {**os.environ, **(env or {})}
        require_home(environment)
        self.port = free_port() if port is None else port
        self._err = tempfile.TemporaryFile()  # noqa: SIM115 - lives as long as the process
        command = [sys.executable, "-P", "-c", PERSON, "web", "serve", "--json"]
        self.process = subprocess.Popen(
            [*command, "--port", str(self.port), *args],
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=self._err,
        )
        self.out: list[str] = []
        self._lines: queue.Queue[str] = queue.Queue()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self.line: dict[str, Any] = {}
        if wait:
            try:
                self.line = json.loads(self._lines.get(timeout=START_TIMEOUT))
            except (queue.Empty, ValueError):
                self.stop(signal.SIGKILL)
                raise AssertionError(f"the server did not start:\n{self.logs}") from None
        self.url: str = self.line.get("url", "")
        self.pair_link: str = (self.line.get("pair") or {}).get("link", "")

    def _read(self) -> None:
        assert self.process.stdout is not None
        for raw in self.process.stdout:
            text = raw.decode(errors="replace")
            self.out.append(text)
            self._lines.put(text)

    @property
    def stderr(self) -> str:
        self._err.seek(0)
        return self._err.read().decode(errors="replace")

    @property
    def logs(self) -> str:
        return "".join(self.out) + self.stderr

    def wait(self, timeout: float = 10.0) -> int:
        code = self.process.wait(timeout)
        self._reader.join(timeout)
        return code

    def stop(self, sig: int = signal.SIGTERM, timeout: float = 10.0) -> int:
        if self.process.poll() is None:
            self.process.send_signal(sig)
        try:
            return self.wait(timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.wait(timeout)
            raise

    def __enter__(self) -> ServerProcess:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


class _Backend:
    """Provides the given object as the backend service."""

    id = "test.backend"
    owner = "test-backend"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def __init__(self, backend: Any) -> None:
        self.backend = backend

    def register(self, api: Any) -> None:
        api.services.provide("core.backend", self.backend, version="1.0")


class StubBackend:
    """A backend for tests whose routes never call it."""

    epoch = "0a0a0a"

    def subscribe(self, fn: Callable[..., None]) -> Callable[[], None]:
        return lambda: None


class InProcessServer:
    """A server in a thread of this process, on a free loopback port.

    `contributors` are booted after the core points; `settings` is the configuration data. The
    process's ACTL_HOME is used; it must be set, to a temporary directory.
    """

    def __init__(
        self,
        contributors: Sequence[Any] = (),
        backend: Any = None,
        *,
        settings: Mapping[str, Any] | None = None,
        hub: Callable[..., Any] | None = None,
        assets: Any = None,
        clock: Any = None,
    ) -> None:
        from agentctl_core.web import listeners, serve

        require_home()
        paths = Paths.from_env()
        paths.ensure()
        data = config.Config(settings or {})
        found = list(contributors)
        if not any(getattr(c, "id", "") == CorePoints.id for c in found):
            found.insert(0, CorePoints())
        found.append(_Backend(backend or StubBackend()))
        self.booted = boot(found, paths=paths, config=data, surface="web", clock=clock)
        sessions = SessionStore(paths, config=data, clock=self.booted.clock)
        self.context = serve.build_context(self.booted, sessions=sessions, assets=assets, hub=hub)
        if self.context.auth is None:
            self.context.auth = local_auth(paths, self.booted.clock)
        bound = listeners.bind(listeners.parse("127.0.0.1:0"))
        self.port = bound.listener.port
        self.url = f"http://127.0.0.1:{self.port}/"
        self._ready = threading.Event()
        self._failure: BaseException | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self.running: Any = None
        self._thread = threading.Thread(target=self._run, args=(serve, bound), daemon=True)
        self._thread.start()
        if not self._ready.wait(START_TIMEOUT) or self._failure:
            raise AssertionError(f"the server did not start: {self._failure!r}")

    def _run(self, serve: Any, bound: Any) -> None:
        async def main() -> None:
            self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
            self.running = serve.Running(self.context, [bound])
            await self.running.start()
            self._ready.set()
            await self._stop.wait()
            await self.running.stop()

        try:
            asyncio.run(main())
        except BaseException as error:
            self._failure = error
            self._ready.set()

    def call(self, fn: Callable[[], Any]) -> None:
        """Run `fn` on the server's event loop."""
        assert self._loop is not None
        self._loop.call_soon_threadsafe(fn)

    def session(self, *, role: str = "owner", fresh: bool = True) -> HttpSession:
        """A paired client, without going through a login route. `fresh` gives it the step-up
        proof that pairing gives."""
        from agentctl_core.auth.types import Identity

        token, device = self.context.sessions.issue(
            Identity("pair", "pair:test"), name="test", role=role, method="pair"
        )
        if fresh:
            self.context.auth.stepup.prove(device.id, "pair")
        session = HttpSession(self.url)
        session.cookie = f"{cookie_name(self.context.instance, False)}={token}"
        session.token = token
        return session

    def pair_link(self, *, role: str = "owner") -> str:
        code = self.context.pairing.create(name="test", role=role)
        return link(self.url, code.code)

    def stop(self) -> None:
        if self._loop is not None and self._stop is not None and self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(10)
        self.booted.bus.close()

    def __enter__(self) -> InProcessServer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


def exchange(
    method: str = "GET",
    path: str = "/api/thing",
    *,
    policy: Any = None,
    headers: Mapping[str, str] | None = None,
    context: Any = None,
    peer: str = "127.0.0.1",
    port: int = 8790,
    query: str = "",
    params: Mapping[str, str] | None = None,
    routed: bool = True,
    listener: Any = None,
    peer_uid: int | None = None,
    peer_port: int = 50000,
    repeated: Sequence[str] = (),
) -> Any:
    """A pipeline Exchange for testing one stage; `headers` are added to a matching Host."""
    from agentctl_core.kernel.contrib import Policy, Route
    from agentctl_core.model.types import Actor
    from agentctl_core.web import bodies
    from agentctl_core.web.pipeline import run

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    sent = {"host": f"127.0.0.1:{port}", **(headers or {})}
    listener = listener or run.Listener("127.0.0.1:8790", "none", "127.0.0.1", port)
    scope = run.Scope(
        method,
        path,
        query,
        sent,
        len(sent),
        100,
        peer,
        listener,
        run.Shared(None),  # type: ignore[arg-type]
        repeated=frozenset(repeated),
        peer_uid=peer_uid,
        peer_port=peer_port,
    )
    route = Route(method, path, lambda req: {}, policy or Policy())
    match = run.Match(route, dict(params or {})) if routed else run.Match(status=404)
    return run.Exchange(
        scope,
        match,
        bodies.BodyReader(receive, limit=1 << 20, timeout=1.0),
        context if context is not None else fake_context(),
        Actor("web", role="viewer"),
        dict(sent),
    )


def local_auth(paths: Paths, clock: Any) -> Any:
    """The AuthRuntime of a server that only this computer can reach."""
    from agentctl_core.auth.exposure import Plan
    from agentctl_core.auth.runtime import AuthRuntime
    from agentctl_core.auth.stepup import StepUp

    plan = Plan((), "", "local", "local", False, ())
    return AuthRuntime(plan, StepUp(paths, clock=clock))


def fake_context(**fields: Any) -> Any:
    """What the stages use of an AppContext; `fields` replace the real login objects."""
    from types import SimpleNamespace

    from agentctl_core.auth.audit import Audit
    from agentctl_core.auth.ratelimit import BASE_LIMITS, RateLimiter
    from agentctl_core.kernel import log
    from agentctl_core.kernel.clock import FakeClock

    require_home()
    paths = Paths.from_env()
    paths.ensure()
    clock = fields.pop("clock", None) or FakeClock()
    values = {
        "clock": clock,
        "instance": "0123456789ab",
        "public_url": None,
        "sessions": SessionStore(paths, clock=clock),
        "limiter": RateLimiter(BASE_LIMITS, clock=clock),
        "audit": Audit(paths, clock=clock),
        "log": log.get("web"),
        "auth": local_auth(paths, clock),
    }
    return SimpleNamespace(**{**values, **fields})


def signed_in(ex: Any, *, role: str = "owner", fresh: bool = True) -> str:
    """Give the exchange's request the cookie of a new device; returns its token. `fresh` gives
    the device a step-up proof."""
    from agentctl_core.auth.types import Identity

    token, device = ex.app.sessions.issue(
        Identity("pair", "pair:test"), name="test", role=role, method="pair"
    )
    if fresh and ex.app.auth:
        ex.app.auth.stepup.prove(device.id, "pair")
    ex.headers["cookie"] = f"{cookie_name(ex.app.instance, False)}={token}"
    return token
