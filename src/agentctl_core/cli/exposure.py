"""The exposure line of `actl doctor`, and the checks of `actl doctor --exposure`."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from agentctl_core.agents import rails
from agentctl_core.auth import exposure, runtime
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.login import LoginService
from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.tailscale import Tailscale
from agentctl_core.kernel.errors import ActlError
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model import ids

if TYPE_CHECKING:
    from agentctl_core.cli.doctor import Check
    from agentctl_core.kernel.boot import Booted


def _check(ident: str, status: str, detail: str, fix: str = "") -> Check:
    from agentctl_core.cli.doctor import Check  # doctor imports this module

    return Check(ident, status, detail, fix)


def _enrolled(booted: Booted) -> exposure.Enrolled:
    paths = booted.paths
    if not paths.state_dir.exists():  # nothing was ever added, and doctor creates nothing
        return exposure.Enrolled()
    service = LoginService(
        SessionStore(paths, config=booted.config),
        Pairing(paths),
        Identities(paths),
        Audit(paths),
        booted.points.items("core.login_providers"),
    )
    return service.enrolled()


def _examine(booted: Booted) -> tuple[exposure.Plan | None, list[exposure.Problem]]:
    """What a start would find: the plan, or None with what is wrong in the configuration."""
    try:
        plan = runtime.plan_for(booted.config)
        found = runtime.problems_of(plan, lambda: _enrolled(booted))
        return plan, found + runtime.file_problems(plan)
    except exposure.ExposureError as error:
        return None, error.problems


def summary(booted: Booted) -> Check:
    plan, problems = _examine(booted)
    named = f"{plan.cls}: " if plan else ""
    if not problems:
        return _check("exposure", "ok", f"{named}may start")
    return _check("exposure", "fail", f"{named}{problems[0].text}", _one_line(problems[0].fix))


def people(booted: Booted) -> Check:
    """People from other machines: whether `actl node call` here believes that a person sent a
    request. Only a doctor that itself runs over ssh can see that all is well."""
    if booted.config.get("fleet.accept_relayed_people", False):
        detail = (
            "people from other machines are believed without ssh being seen: every program that "
            "runs as you on this machine can then act as you here: answer prompts, kill and "
            "delete agents"
        )
        return _check("people", "warn", detail, "remove [fleet] accept_relayed_people")
    state = rails.relay_state()
    if state in ("no_proc", "namespace", "tailscale", "sshd_user"):
        detail = f"people from other machines are not believed: {rails.RELAY_WHY[state]}"
        fix = (
            "if you accept what it gives up, set [fleet] accept_relayed_people = true in "
            "config.toml"
        )
        if state != "no_proc":  # there no sshd could be seen either
            fix = f"reach this machine through a root-owned sshd, or, {fix}"
        return _check("people", "warn", detail, fix)
    detail = "people from other machines are believed over ssh with a root-owned sshd"
    if state == "ssh":
        return _check("people", "ok", f"{detail}: this was seen")
    # not inventory.own(), which makes the state directory: doctor only looks
    seen = f"it can only be seen over ssh: ssh {ids.own_host(booted.config)} actl doctor"
    return _check("people", "ok", f"{detail}; {seen}")


def _one_line(fix: str) -> str:
    return " ".join(fix.split("\n"))


def checks(booted: Booted) -> list[Check]:
    plan, problems = _examine(booted)
    failed = [_check("start", "fail", p.text, p.fix) for p in problems]
    if plan is None:
        return failed
    data = _web_json(booted)
    found = [_listen(spec) for spec in plan.listeners]
    found.append(_check("url", "ok", plan.public_url or "web.public_url is not set"))
    found.append(_check("class", "ok", f"{plan.cls} (public URL: {plan.url_class})"))
    found.append(_methods(booted))
    found += failed or [_check("start", "ok", "the server may start")]
    found += _tailscale(booted, plan)
    found += [check for spec in plan.listeners for check in _files(spec)]
    found += _bad_hosts(data)
    return found


def _listen(spec: exposure.ListenSpec) -> Check:
    tls = "TLS" if spec.tls_cert else "no TLS"
    detail = f"{spec.address}: class {spec.cls}, trust {spec.trust}, {tls}"
    return _check("listen", "ok", detail)


def _methods(booted: Booted) -> Check:
    try:
        found = _enrolled(booted)
    except Exception as error:
        return _check("methods", "warn", f"cannot count them: {error}", "see the boot checks")
    kind = "none"
    if found.password:
        kind = "with code" if found.totp else "without code"
    detail = (
        f"{len(found.passkey_rp_ids)} passkeys, password {kind}, {found.identities} identities,"
        f" {found.sso} single sign-on, {found.owner_devices} paired devices"
    )
    return _check("methods", "ok", detail)


def _tailscale(booted: Booted, plan: exposure.Plan) -> Iterator[Check]:
    if not exposure.wants_tailnet(plan):
        return
    fix = "start Tailscale, and turn on HTTPS certificates for your tailnet"
    try:
        status = Tailscale(booted.config).status()
        domains = status.get("CertDomains") or []
    except Exception as error:
        yield _check("tailscale", "warn", f"`tailscale status` failed: {error}", fix)
        return
    host = (urlsplit(plan.public_url).hostname or "").rstrip(".")
    if host and host not in domains:
        yield _check("tailscale", "warn", f"no certificate for {host} on this machine", fix)
    else:
        yield _check("tailscale", "ok", "`tailscale status` works")


def _files(spec: exposure.ListenSpec) -> Iterator[Check]:
    """The unix socket or the proxy's secret file of a listener."""
    if spec.kind == "unix":
        yield _socket(spec)
    elif spec.trust == "proxy" and spec.proxy_secret_file:
        path = spec.proxy_secret_file
        try:
            size = len(runtime.read_secret(path))
        except ValueError as error:
            fix = f"write at least 32 random bytes to it and chmod 600 {path}"
            yield _check("proxy", "fail", f"{path}: {error}", fix)
        else:
            yield _check("proxy", "ok", f"{path}: private, {size} bytes")


def _socket(spec: exposure.ListenSpec) -> Check:
    if spec.trust == "proxy" and (why := runtime.socket_dir_problem(spec.path)):
        return _check("socket", "fail", why, "put the socket in a directory only you can write")
    try:
        info = os.lstat(spec.path)
    except OSError:
        return _check("socket", "ok", f"{spec.path} is made at the start")
    wanted = 0o660 if spec.group else 0o600
    detail = f"{spec.path}: mode {stat.S_IMODE(info.st_mode):o}, group {info.st_gid}"
    if stat.S_IMODE(info.st_mode) & ~wanted:
        return _check("socket", "fail", detail, f"chmod {wanted:o} {spec.path}")
    return _check("socket", "ok", detail)


def _web_json(booted: Booted) -> dict:
    path = booted.paths.state_dir / "web.json"
    try:
        return JsonStore(path).read() if path.exists() else {}
    except (ActlError, OSError):
        return {}  # the server checks of `actl doctor` say so


def _bad_hosts(data: dict) -> Iterator[Check]:
    rows = data.get("bad_hosts")
    hosts = (
        [str(r.get("host")) for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    )
    for host in dict.fromkeys(hosts):
        detail = (
            f"requests arrived for an unlisted host {host}; add it as web.public_url if it is yours"
        )
        yield _check("host", "warn", detail, "see web.public_url in docs/deploy/README.md")
