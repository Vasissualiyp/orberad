"""What one server process knows about how it is exposed and who is proving what, and the
file and process reads that `auth.exposure`, being pure, leaves out."""

from __future__ import annotations

import asyncio
import contextlib
import grp
import ipaddress
import os
import ssl
import stat
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import exposure
from agentctl_core.auth.tailscale import Tailscale
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import Clock, iso
from agentctl_core.model.types import Actor

if TYPE_CHECKING:
    from agentctl_core.auth.audit import Audit
    from agentctl_core.auth.setup import SetupState
    from agentctl_core.auth.stepup import StepUp

BAD_HOSTS = 20
BAD_HOSTS_EVERY = 60.0
_SETUP_ENDED = {
    "expired": "setup mode ended after 15 minutes without a sign-in method",
    "aborted": "setup mode ended after too many wrong setup codes",
}
HOST_MAX = 255
SECRET_MIN = 32
SECRET_MAX = 4096


@dataclass
class AuthRuntime:
    plan: exposure.Plan
    stepup: StepUp
    setup: SetupState | None = None
    tailscale: Any = None  # auth.tailscale.Tailscale when a listener or address needs it
    bad_hosts: deque[tuple[str, float]] = field(default_factory=lambda: deque(maxlen=BAD_HOSTS))

    def note_bad_host(self, host: str, now: float) -> None:
        """Remember a refused Host (cut short; a client chooses it) for `actl doctor`."""
        self.bad_hosts.append((host[:HOST_MAX], now))


def tailscale_facts(status: Any) -> tuple[tuple[str, ...], str]:
    """(own addresses, MagicDNS suffix) of `tailscale status --json`; empty for what is not so."""
    status = status if isinstance(status, Mapping) else {}
    own = status.get("Self")
    ips = own.get("TailscaleIPs") if isinstance(own, Mapping) else None
    found = []
    for ip in ips if isinstance(ips, list) else []:
        with contextlib.suppress(ValueError):
            found.append(str(ipaddress.ip_address(ip)) if isinstance(ip, str) else "")
    suffix = status.get("MagicDNSSuffix")
    return tuple(filter(None, found)), suffix if isinstance(suffix, str) else ""


def plan_for(config: Any, *, port: int | None = None) -> exposure.Plan:
    """The plan of the configuration, asking Tailscale only when the configuration names it. When
    that fails, no address counts as the tailnet, which is the stricter reading."""
    plan = exposure.classify(config, port=port, own_uid=os.getuid())
    if not exposure.wants_tailnet(plan):
        return plan
    try:
        ips, suffix = tailscale_facts(Tailscale(config).status())
    except Exception as error:
        log.get("auth").warning("tailscale status failed: %s", error)
        return plan
    return exposure.classify(
        config, port=port, tailnet_ips=ips, magic_suffix=suffix, own_uid=os.getuid()
    )


def problems_of(
    plan: exposure.Plan, enrolled: Callable[[], exposure.Enrolled]
) -> list[exposure.Problem]:
    """`exposure.check`, counting the sign-in methods only when the answer depends on them. A
    count that fails counts as nothing enrolled."""
    problems = exposure.check(plan, exposure.Enrolled())
    if not any(problem.code == "no_method" for problem in problems):
        return problems
    try:
        found = enrolled()
    except Exception:
        log.get("auth").exception("cannot count the sign-in methods")
        return problems
    return exposure.check(plan, found)


def read_secret(path: str) -> bytes:
    """The proxy's secret: a private regular file of this user, at least 32 bytes without the
    white space around them. ValueError says what is wrong."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("it is not a regular file")
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("it must belong to you with mode 0600 or 0400")
            secret = os.read(fd, SECRET_MAX + 1)
        finally:
            os.close(fd)
    except OSError as error:
        raise ValueError(error.strerror or str(error)) from None
    if len(secret) > SECRET_MAX:
        raise ValueError(f"it holds more than {SECRET_MAX} bytes")
    secret = secret.strip()
    if len(secret) < SECRET_MIN:
        raise ValueError(f"it holds less than {SECRET_MIN} bytes")
    return secret


def tls_problem(spec: exposure.ListenSpec) -> str:
    """Why the TLS files of a listener do not work; "" when they do or there are none."""
    if not spec.tls_cert:
        return ""
    try:
        # An empty password: a protected key must fail here, not ask on the terminal.
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
            spec.tls_cert, spec.tls_key, password=lambda: ""
        )
    except (OSError, ValueError) as error:
        return f"{spec.tls_cert} and {spec.tls_key} are not a usable certificate and key ({error})"
    return ""


def file_problems(plan: exposure.Plan) -> list[exposure.Problem]:
    """What would stop the listeners of a checked plan from being bound: TLS files, the group of
    a socket, the directory of a proxy's socket."""
    found = []
    for spec in plan.listeners:
        causes = [(tls_problem(spec), "set tls_cert and tls_key to files that work")]
        if spec.kind == "unix" and spec.trust == "proxy":
            why = socket_dir_problem(spec.path)
            causes.append((why and f"proxy_proof: {why}", "chmod 700 that directory"))
        if (
            spec.kind == "unix"
            and spec.group
            and spec.group not in {g.gr_name for g in grp.getgrall()}
        ):
            causes.append((f"there is no group {spec.group!r}", "set group to one that exists"))
        found += [
            exposure.Problem("files", f"{spec.address}: {why}.", fix) for why, fix in causes if why
        ]
    return found


def socket_dir_problem(path: str) -> str:
    """Why the directory of a proxy's unix socket proves nothing; "" when it is private. The
    socket is the proof, so nobody else may be able to replace it."""
    directory = os.path.dirname(path)
    try:
        info = os.stat(directory)
    except OSError as error:
        return f"{directory}: {error.strerror or error}"
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        return f"{directory} must be yours and not writable by group or others"
    return ""


async def watch_setup(
    auth: AuthRuntime,
    enrolled: Callable[[], exposure.Enrolled],
    audit: Audit,
    end: Callable[[int, str], None],
    *,
    every: float = 1.0,
) -> None:
    """Follow setup mode to its end: the server goes on as a normal one, or `end` stops it."""
    while (setup := auth.setup) is not None:
        state = setup.tick()
        if state in {"waiting", "paired"}:
            await asyncio.sleep(every)
            continue
        if state != "done":  # the enrolment that ends setup writes its own line
            audit.write("setup.end", result="ok", actor=Actor("web"), args={"reason": state})
            end(3, _SETUP_ENDED[state])
            return
        if problems := problems_of(auth.plan, enrolled):
            end(3, f"setup added no sign-in method that counts: {problems[0].text}")
            return
        auth.setup = None
        log.get("auth").info("setup finished")


async def watch_bad_hosts(
    auth: AuthRuntime,
    write: Callable[[list[dict[str, str]]], None],
    clock: Clock,
    *,
    every: float = 1.0,
) -> None:
    """Hand the refused Host names to `write` (for web.json), at most once a minute."""
    written: list[tuple[str, float]] = []
    next_write = 0.0
    while True:
        seen = list(auth.bad_hosts)
        if seen != written and clock.monotonic() >= next_write:
            write([{"host": host, "at": iso(at)} for host, at in seen])
            written, next_write = seen, clock.monotonic() + BAD_HOSTS_EVERY
        await asyncio.sleep(every)
