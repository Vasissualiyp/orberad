"""`actl web serve`: one server per home, from the first lock to the last byte."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import logging
import os
import signal
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TextIO

from agentctl_core import __version__, builtin
from agentctl_core.agents import attach, launchsettings, rails
from agentctl_core.auth import exposure, runtime
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.login import LoginService
from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.ratelimit import BASE_LIMITS, RateLimiter
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.setup import SetupState
from agentctl_core.auth.stepup import StepUp
from agentctl_core.auth.tailscale import Tailscale
from agentctl_core.harness import registry
from agentctl_core.kernel import config, log, workers
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.errors import ActlError
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import safe, trial
from agentctl_core.web import app, cmd, listeners, restart
from agentctl_core.web.context import AppContext
from agentctl_core.web.contrib import WebCore
from agentctl_core.web.pipeline import run as pipeline
from agentctl_core.web.settingsfile import SettingsFile
from agentctl_core.web.statefile import StateFile, started

THREADS = 16
CANCEL_STREAMS_AFTER = 0.5
SETUP_METHODS = ("passkey", "password")
STEP_UP_S, STEP_UP_MIN_S = 600.0, 60.0


def _number(settings: config.Config, key: str, default: float) -> float:
    value = settings.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        return default
    return value


def build_context(
    booted: Booted,
    *,
    sessions: SessionStore,
    assets: Any = None,
    hub: Callable[[AppContext], Any] | None = None,
    auth: runtime.AuthRuntime | None = None,
) -> AppContext:
    """Everything a handler can reach, from a booted process."""
    paths, points, clock = booted.paths, booted.points, booted.clock
    if auth is None:  # no server: the plan of the configuration alone, without Tailscale
        plan = exposure.classify(booted.config, own_uid=os.getuid())
        auth = runtime.AuthRuntime(plan, _step_up(booted))
    backend = booted.services.require("core.backend", ">=1,<2")
    pairing = Pairing(paths, clock=clock)
    identities = Identities(paths, clock=clock)
    audit = Audit(paths, clock=clock)
    limits = {**BASE_LIMITS, **{c.name: c.per_minute for c in points.items("core.rate_limits")}}
    context = AppContext(
        backend=backend,
        bus=booted.bus,
        points=points,
        services=booted.services,
        config=SettingsFile(paths, booted.config, points).server_config(),
        paths=paths,
        clock=clock,
        sessions=sessions,
        pairing=pairing,
        login=LoginService(
            sessions,
            pairing,
            identities,
            audit,
            points.items("core.login_providers"),
            stepup=auth.stepup,
            config=booted.config,
        ),
        identities=identities,
        limiter=RateLimiter(limits, clock=clock),
        audit=audit,
        journal=Journal(paths.journal_dir, clock=clock),
        hub=None,
        assets=assets,
        epoch=backend.epoch,
        version=__version__,
        build=str(getattr(assets, "build", "")),
        instance=paths.instance().id,
        public_url=booted.config.get("web.public_url") or None,
        report=booted.report,
        log=log.get("web"),
        auth=auth,
        answer_from=tuple(booted.config.get("agents.answer_from", [])),
    )
    if hub is not None:
        context.hub = hub(context)
    return context


def _step_up(booted: Booted) -> StepUp:
    window = _number(booted.config, "web.session.step_up_s", STEP_UP_S)
    return StepUp(booted.paths, clock=booted.clock, window=max(STEP_UP_MIN_S, window))


class Running:
    """The servers of one process inside a running event loop."""

    def __init__(self, context: AppContext, bound: Sequence[listeners.Bound]) -> None:
        settings = context.config
        threads = int(_number(settings, "web.threads", THREADS))
        self.context, self.bound = context, list(bound)
        self.shared = pipeline.Shared(
            ThreadPoolExecutor(max_workers=max(1, threads), thread_name_prefix="actl-web"),
            body_timeout=_number(settings, "web.body_timeout_s", 30.0),
        )
        table = app.RouteTable(context.points.items("core.routes"))
        header_timeout = _number(settings, "web.header_timeout_s", 10.0)
        self.servers = [
            listeners.server(
                app.App(table, context, item.listener, self.shared),
                header_timeout=header_timeout,
                tls=item.tls,
            )
            for item in self.bound
        ]
        self.tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        self.tasks = [
            asyncio.create_task(server.serve(sockets=[item.sock]))
            for server, item in zip(self.servers, self.bound, strict=True)
        ]
        while not all(server.started for server in self.servers):
            done = [task for task in self.tasks if task.done()]
            if done:
                await done[0]
                raise ActlError("the server stopped while starting")
            await asyncio.sleep(0.01)

    async def stop(self) -> None:
        """End every stream at once, then let the other requests finish."""
        self.shared.closing.set()
        if self.context.hub is not None:
            try:
                self.context.hub.shutdown()
            except Exception:
                self.context.log.exception("cannot close the event streams")
        for server in self.servers:
            server.should_exit = True
        loop = asyncio.get_running_loop()
        loop.call_later(
            CANCEL_STREAMS_AFTER, lambda: [task.cancel() for task in list(self.shared.pumps)]
        )
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.shared.executor.shutdown(wait=False, cancel_futures=True)
        for item in self.bound:
            item.close()


@contextlib.contextmanager
def _only_server(paths: Paths):
    """Hold state/web.lock for the life of the server; yields False when another one does."""
    fd = os.open(paths.state_dir / "web.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def _already_running(paths: Paths) -> int:
    data = JsonStore(paths.state_dir / "web.json").read()
    urls = data.get("urls")
    where = f" at {urls[0]} (pid {data.get('pid')})" if urls else ""
    print(f"actl: a server for this home is already running{where}", file=sys.stderr)
    return 1


def _log_to_stderr() -> None:
    logger = log.get("actl")
    if not os.environ.get("ACTL_LOG"):
        logger.setLevel(logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    server = logging.getLogger("uvicorn.error")
    server.addHandler(handler)
    server.setLevel(logging.WARNING)


def serve(args: Any, out: TextIO | None = None) -> int:
    out = out or sys.stdout
    paths = Paths.from_env()
    settings = config.load(paths)
    paths.ensure()
    restart.hold()
    with _only_server(paths) as ours:
        if not ours:
            return _already_running(paths)
        StateFile(paths).remove()  # left by a server that was killed
        safe.begin(paths)
        try:
            status = _serve(args, out, paths, settings)
        except exposure.ExposureError as error:
            lines = ["actl: refusing to start:", *exposure.problem_lines(error.problems)]
            print("\n".join(lines), file=sys.stderr)
            return 2
        except listeners.ListenRefused as error:
            print(f"actl: {error}", file=sys.stderr)
            return 2
        except listeners.ListenFailed as error:
            print(f"actl: {error}", file=sys.stderr)
            return 1
        finally:
            trial.stop_all()  # a plugin job's trial must not outlive the server
            # A refused start is no crash: only a process that died keeps the marker.
            safe.end(paths)
    if status == 0 and restart.requested():
        restart.exec_self()  # outside the lock, with every listener closed
    return status


def _boot(args: Any, paths: Paths, settings: config.Config) -> tuple[Booted, SessionStore]:
    fixture = None
    if args.fixture:
        fixture = {"seed": args.seed, "clock": args.clock, "speed": args.speed}
        fixture["crowd"] = getattr(args, "crowd", 0)
        fixture["hostile"] = getattr(args, "hostile", False)
    found = builtin.contributors(
        config=settings,
        env=os.environ,
        backend="fixture" if args.fixture else "real",
        fixture=fixture,
        surface="web",
    )
    booted = boot(
        found,
        paths=paths,
        config=settings,
        surface="web",
        disabled=builtin.disabled_owners(settings),
    )
    registry.install(booted.points.items("core.harnesses"))
    launchsettings.install_from(booted.points)
    attach.install_openers(booted.points.items("core.attach_openers"))
    web = next(c for c in found if isinstance(c, WebCore))
    return booted, web.sessions


def _serve(args: Any, out: TextIO, paths: Paths, settings: config.Config) -> int:
    """Boot, work out the exposure and check it; only then bind anything."""
    from agentctl_core.web.assets import AssetIndex
    from agentctl_core.web.sse.hub import Hub

    _log_to_stderr()
    booted, sessions = _boot(args, paths, settings)
    try:
        plan = runtime.plan_for(settings, port=args.port)
        tailscale = Tailscale(settings) if exposure.wants_tailnet(plan) else None
        auth = runtime.AuthRuntime(plan, _step_up(booted), tailscale=tailscale)
        context = build_context(
            booted,
            sessions=sessions,
            assets=AssetIndex.build(booted.points.items("core.assets")),
            hub=Hub,
            auth=auth,
        )
        problems = runtime.problems_of(plan, context.login.enrolled)
        if problems:
            if not (args.setup and exposure.setup_possible(plan, problems)):
                print(exposure.refusal(plan, problems), file=sys.stderr)
                return 2
            auth.setup = SetupState(
                clock=booted.clock, allowed=SETUP_METHODS, totp_required=plan.cls == "public"
            )
        elif args.setup:
            print("Setup mode is not needed: this server may start as it is.", file=sys.stderr)
        bound = listeners.open_listeners(plan)
        try:
            if auth.setup is not None:
                context.audit.write("setup.start", result="ok", actor=rails.cli_actor())
            ended = asyncio.run(_main(args, out, context, bound))
        finally:
            restart.hold()  # the loop took its handler along
            for item in bound:
                item.close()
    finally:
        booted.bus.close()
    if ended:
        print(f"actl: {ended[1]}", file=sys.stderr)
        return ended[0]
    return 0


async def _main(
    args: Any, out: TextIO, context: AppContext, bound: list[listeners.Bound]
) -> tuple[int, str] | None:
    """Serve until a signal asks to stop; (exit status, why) when something else ended it."""
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    over: asyncio.Future[tuple[int, str]] = loop.create_future()

    def end(status: int, why: str) -> None:
        if not over.done():
            over.set_result((status, why))

    def watcher_ended(task: asyncio.Task[None]) -> None:
        state.update(setup=context.auth.setup is not None)  # watch_setup ends with the setup
        if not task.cancelled() and (error := task.exception()):
            context.log.error("a watcher failed", exc_info=error)
            end(1, "the server cannot watch its own state; see the log")

    for number in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(number, restart.stop_and(stop.set))
    asked = restart.request_and(stop.set)

    def on_restart() -> None:
        if context.auth.setup is None:
            asked()
        else:
            context.log.warning("not restarting: finish the setup first")

    loop.add_signal_handler(signal.SIGUSR1, on_restart)
    running = Running(context, bound)
    state = StateFile(context.paths)
    watchers: list[asyncio.Task[None]] = []
    supervisor = workers.Supervisor(
        context.points,
        context.clock,
        context.log,
        watched=lambda: context.hub is not None and context.hub.watched(),
        on_change=lambda: state.update(workers=supervisor.status()),
    )
    try:
        _listen(context)
        await running.start()
        urls = [item.url for item in running.bound]
        state.write(**started(context, urls, fixture=args.fixture, workers=supervisor.status()))
        safe.up(context.paths)
        supervisor.start()
        state.update(workers=supervisor.status())
        cmd.banner(args, out, context, urls)
        jobs = (
            runtime.watch_setup(context.auth, context.login.enrolled, context.audit, end),
            runtime.watch_bad_hosts(
                context.auth, lambda rows: state.update(bad_hosts=rows), context.clock
            ),
        )
        for job in jobs:
            watchers.append(asyncio.create_task(job))
            watchers[-1].add_done_callback(watcher_ended)
        stopped = asyncio.create_task(stop.wait())
        await asyncio.wait([stopped, over, *running.tasks], return_when=asyncio.FIRST_COMPLETED)
        stopped.cancel()
        if over.done():
            return over.result()
        return None if stop.is_set() else (1, _ended(running))
    finally:
        for task in watchers:
            task.cancel()
        await running.stop()
        supervisor.stop(2.0)
        state.remove()


def _listen(context: AppContext) -> None:
    """Journal and notification ears are up before a request, a plugin's worker or a look at us."""
    for name in ("core.live", "core.notify"):
        try:
            if service := context.services.get(name):
                service.listen()
        except Exception:  # its worker tries again, and says what is wrong
            context.log.exception("%s cannot listen yet", name)


def _ended(running: Running) -> str:
    """One line about the listener whose server task finished without being asked to."""
    for task, item in zip(running.tasks, running.bound, strict=True):
        if task.done():
            error = None if task.cancelled() else task.exception()
            why = " ".join(f"{type(error).__name__}: {error}".split()) if error else "no error"
            return f"the server on {item.url} stopped unexpectedly ({why})"
    return "a server stopped unexpectedly"
