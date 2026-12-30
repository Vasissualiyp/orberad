"""The routes of signing in and of the sign-in methods, and the handlers of the latter.

routes() runs while the built-ins register, so anything heavy is imported inside the handlers.
"""

from __future__ import annotations

import base64
import hashlib
import threading
from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.kernel.errors import Denied, NotFound, Refused
from agentctl_core.kernel.lazy import lazy

if TYPE_CHECKING:
    from agentctl_core.auth.exposure import Enrolled
    from agentctl_core.auth.types import Device, LoginContext
    from agentctl_core.web.http import Request, Response

# The methods this page may add. Others (Tailscale and plugins' identities) are added on the
# host: it is the riskiest change, and the host proves the owner best.
WEB_ENROL = ("passkey", "password")
CLASS_WORDS = {
    "local": "this computer",
    "tailnet": "your tailnet",
    "lan": "your local network",
    "public": "the internet",
}
_REMOVING = threading.Lock()  # one removal at a time, so two cannot each leave the other's


def _get(path: str, target: str, role: str = "owner", **policy: Any) -> Route:
    handler = lazy(f"agentctl_core.web.routes.{target}")
    return Route("GET", path, handler, Policy(role=role, body="none", **policy))


def _post(path: str, target: str, role: str = "owner", **policy: Any) -> Route:
    handler = lazy(f"agentctl_core.web.routes.{target}")
    return Route("POST", path, handler, Policy(role=role, **policy))


def _change(path: str, target: str, audit: str | None, **policy: Any) -> Route:
    """A change of a sign-in method: it needs a fresh proof."""
    return _post(path, f"account:{target}", step_up=True, rate="control", audit=audit, **policy)


def routes() -> list[Route]:
    enrol = "/api/login/{provider}/enrol"
    return [
        _get("/login/state", "login:state", "public", setup_ok=True),
        _post(
            "/login/setup", "login:setup_code", "public", setup_ok=True, rate="pair", max_body=4096
        ),
        _get("/login/{provider}/callback", "login:callback", "public"),
        _get("/api/login", "account:overview"),
        _post("/api/login/step-up/begin", "account:step_up_begin", rate="authfail"),
        _post("/api/login/step-up", "account:step_up", rate="authfail", audit="login.step_up"),
        _change(f"{enrol}/begin", "enrol_begin", None, setup_ok=True),
        _change(enrol, "enrol", "login.enrol", setup_ok=True),
        _change("/api/login/{provider}/remove", "remove", "login.remove"),
        _change("/api/login/recovery", "recovery", "login.recovery"),
        _change("/api/login/unblock", "unblock", "login.unblock"),
        _change("/api/login/machines/forget", "forget_machine", None),
    ]


def _json(obj: Any) -> Response:
    from agentctl_core.web.http import Response

    return Response.json(obj)


def _passkey_id(subject: str) -> str:
    """The short id a passkey is listed by: of its credential id, which is its subject."""
    try:
        raw = base64.urlsafe_b64decode(subject + "=" * (-len(subject) % 4))
    except ValueError:
        return ""
    return hashlib.sha256(raw).hexdigest()[:8]


def _passkey_subjects(listing: Mapping[str, Any]) -> dict[str, str]:
    items = listing["items"]
    return {_passkey_id(e["subject"]): e["subject"] for e in items if e["provider"] == "passkey"}


def _provider(req: Request, provider_id: str) -> Any:
    """The provider, or None in a process that has none of that name."""
    try:
        return req.app.login.provider(provider_id)
    except NotFound:
        return None


def _using(devices: list[Device], method: str, subject: str | None = None) -> int:
    return sum(d.method == method and (subject is None or d.subject == subject) for d in devices)


def _exposure(req: Request) -> dict[str, Any]:
    from agentctl_core.web.routes.session import insecure

    plan = req.app.auth.plan if req.app.auth else None
    return {
        "class": plan.cls if plan else "local",
        "public_url": plan.public_url if plan else "",
        "listeners": [
            {"address": x.address, "trust": x.trust, "class": x.cls, "tls": bool(x.tls_cert)}
            for x in (plan.listeners if plan else ())
        ],
        "insecure": insecure(req),
    }


def overview(req: Request) -> Response:
    """Everything the devices page shows about sign-in methods. No secret, no key."""
    from agentctl_core.web.routes.login import context
    from agentctl_core.web.routes.loginways import identity_methods

    ctx = context(req)
    devices = req.app.sessions.devices()
    listing = req.app.identities.list()
    subjects = _passkey_subjects(listing)
    passkey, password = _provider(req, "passkey"), _provider(req, "password")
    passkeys = [
        {
            "id": row["id"],
            "label": row.get("label", ""),
            "rp_id": row.get("rp_id", ""),
            "created": row.get("created"),
            "last_used": row.get("last_used"),
            "transports": row.get("transports", []),
            "here": bool(ctx.rp_id) and row.get("rp_id") == ctx.rp_id,
            "devices": _using(devices, "passkey", subjects.get(row["id"], "")),
        }
        for row in (passkey.passkeys() if passkey else [])
    ]
    known = password.state() if password else {}
    until = req.app.auth.stepup.fresh(req.device.id) if req.app.auth and req.device else None
    methods = req.app.login.methods(ctx)
    return _json(
        {
            "exposure": _exposure(req),
            "rp_id": ctx.rp_id,
            "methods": methods,
            "identity_methods": identity_methods(req, methods),
            "passkeys": passkeys,
            "password": {
                "set": bool(known.get("set")),
                "set_at": known.get("set_at"),
                "totp": bool(known.get("totp")),
                "recovery_left": known.get("recovery_left", 0),
                "devices": _using(devices, "password"),
            },
            "identities": [
                {
                    "provider": e["provider"],
                    "subject": e["subject"],
                    "label": e.get("label", ""),
                    "added": e.get("added"),
                    "devices": _using(devices, e["provider"], e["subject"]),
                }
                for e in listing["items"]
                if e["provider"] not in WEB_ENROL
            ],
            "blocked": [
                {
                    "provider": e["provider"],
                    "device_hint": e["device_hint"],
                    "label": e.get("label", ""),
                    "at": e.get("at"),
                }
                for e in listing["blocked"]
            ],
            "machines": [
                {
                    "provider": e["provider"],
                    "device_hint": e["device_hint"],
                    "label": e.get("label", ""),
                    "at": e.get("at"),
                }
                for e in listing["machines"]
            ],
            "step_up": {"until": iso(until) if until else None},
        }
    )


def step_up_begin(req: Request) -> Response:
    from agentctl_core.web.routes import login
    from agentctl_core.web.routes.session import bad, field

    started = login.time.monotonic()
    if field(req, "method") != "passkey":
        raise bad("only a passkey has a first step")
    try:
        answer = req.app.login.begin("passkey", login.context(req), req.json, purpose="step_up")
    except (Denied, Refused):
        return login._refused(req, None, started)
    return _json(answer)


def step_up(req: Request) -> Response:
    """A fresh proof that it is the owner at the keyboard."""
    from agentctl_core.web.routes import login
    from agentctl_core.web.routes.session import bad, field

    started = login.time.monotonic()
    method = field(req, "method")
    if method not in ("passkey", "password", "code"):
        raise bad("method must be passkey, password or code")
    try:
        until = req.app.login.step_up(req.device, method, login.context(req), req.json)
    except (Denied, Refused):
        return login._refused(req, None, started)
    return _json({"until": iso(until)})


def _enrolment(req: Request) -> tuple[str, LoginContext, Any]:
    """The provider, context and running setup of an enrolment that may go on."""
    from agentctl_core.web.routes import login

    provider_id = req.params["provider"]
    req.app.login.provider(provider_id)  # NotFound for a name nobody has
    if provider_id not in WEB_ENROL:
        raise Refused("bad_request", "this sign-in method is added on the host: actl web login add")
    ctx = login.context(req)
    if not ctx.secure:
        raise Refused("bad_request", "sign-in methods cannot be set over plain HTTP")
    if provider_id == "passkey" and not ctx.rp_id:
        raise Refused("bad_request", "passkeys need a name, not an address")
    setup = login.active_setup(req)
    if setup is not None:
        if provider_id not in setup.allowed:
            raise Refused("bad_request", "setup cannot add this sign-in method")
        host = login.public_host(req)
        if provider_id == "passkey" and ctx.rp_id != host:
            raise Refused("bad_request", f"a passkey made here would not count for {host}")
    return provider_id, ctx, setup


def enrol_begin(req: Request) -> Response:
    from agentctl_core.web.routes.session import field, qr_data_url

    provider_id, ctx, setup = _enrolment(req)
    must = ctx.exposure == "public" or (setup is not None and setup.totp_required)
    if provider_id == "password" and must and field(req, "totp", required=False) == "off":
        raise Refused("bad_request", "from the internet a password needs an authenticator code")
    answer = req.app.login.begin(provider_id, ctx, req.json or {}, purpose="enrol")
    if provider_id == "password" and "otpauth" in answer:
        answer = {**answer, "qr": qr_data_url(answer["otpauth"])}
    return _json(answer)


def enrol(req: Request) -> Response:
    from agentctl_core.web.routes.session import announce_revoked

    provider_id, ctx, setup = _enrolment(req)
    password = _provider(req, "password") if provider_id == "password" else None
    changing = password is not None and password.state()["set"]
    by = "setup" if setup is not None else req.device.id
    body = req.json or {}
    subject = req.app.login.enrol(provider_id, ctx, body, by=by)
    out: dict[str, Any] = {"subject": subject.subject, "label": subject.label}
    if password is not None and (codes := password.take_recovery_codes()):
        out["recovery"] = codes  # a new authenticator secret came with them
    if changing:
        gone = req.app.login.revoke_method("password", keep=req.device.id)
        announce_revoked(req, gone)
    answer = _json(out)
    if setup is not None:
        _end_setup(req, setup, answer)
    return answer


def _end_setup(req: Request, setup: Any, answer: Response) -> None:
    """The first method is in: the setup session is over and its cookie goes."""
    from agentctl_core.auth.sessions import clear_cookie
    from agentctl_core.auth.setup import setup_cookie_name
    from agentctl_core.model.types import Actor
    from agentctl_core.web.routes.session import secure

    setup.finish()
    req.app.audit.write(
        "setup.end",
        result="ok",
        actor=Actor(surface="web"),
        address=req.client,
        args={"reason": "done"},
    )
    name = setup_cookie_name(req.app.instance, secure(req))
    answer.cookies.append(clear_cookie(name, secure=secure(req)))


def _without(req: Request, provider: Any, subject: str) -> Enrolled:
    """What the exposure check would count once this method is gone; NotFound if it is not there."""
    before = req.app.login.enrolled()
    devices = req.app.sessions.devices()
    mine = req.device.id if req.device else None
    lost = [
        d
        for d in devices
        if d.method == provider.id
        and d.role == "owner"
        and d.id != mine
        and (provider.id == "password" or d.subject == subject)
    ]
    after = replace(before, owner_devices=max(0, before.owner_devices - len(lost)))
    if provider.id == "password":
        if not provider.state()["set"]:
            raise NotFound("no password is set")
        return replace(after, password=False, totp=False)
    listed = req.app.identities.list()["items"]
    if not any((e["provider"], e["subject"]) == (provider.id, subject) for e in listed):
        raise NotFound("no such sign-in method")
    if provider.id == "passkey":
        wanted = _passkey_id(subject)
        rp_ids = list(after.passkey_rp_ids)
        for row in provider.passkeys():
            if row["id"] == wanted and row.get("rp_id") in rp_ids:
                rp_ids.remove(row["rp_id"])
                break
        return replace(after, passkey_rp_ids=tuple(rp_ids))
    from agentctl_core.auth.login import counted_as

    counted = counted_as(provider)
    if counted is not None:
        return replace(after, **{counted: max(0, getattr(after, counted) - 1)})
    return after


def _keep_exposure_covered(req: Request, after: Enrolled) -> None:
    """Refuse a removal that leaves no method that fits how exposed this server is."""
    from agentctl_core.auth.exposure import check

    if req.app.auth is None:
        return
    plan = req.app.auth.plan

    def uncovered(enrolled: Enrolled) -> bool:
        return any(problem.code == "no_method" for problem in check(plan, enrolled))

    if uncovered(after) and not uncovered(req.app.login.enrolled()):
        raise Refused(
            "last_method",
            f"This is the last sign-in method that fits {CLASS_WORDS[plan.cls]}. "
            "Add another one first.",
        )


def remove(req: Request) -> Response:
    from agentctl_core.web.routes.session import announce_revoked, field

    provider = req.app.login.provider(req.params["provider"])
    subject = field(req, "subject")
    keep = req.device.id if req.device else None
    with _REMOVING:
        if provider.id == "passkey":  # the page knows a passkey by its short id
            subject = _passkey_subjects(req.app.identities.list()).get(subject, subject)
        _keep_exposure_covered(req, _without(req, provider, subject))
        gone = req.app.login.remove(provider.id, subject, keep=keep, by=keep or "")
    announce_revoked(req, gone)
    return _json({"removed": True, "signed_out": gone})


def recovery(req: Request) -> Response:

    password = req.app.login.provider("password")
    if not password.state()["totp"]:
        raise Refused("bad_request", "turn on the authenticator code first")
    return _json({"recovery": password.new_recovery_codes()})


def unblock(req: Request) -> Response:
    from agentctl_core.web.routes.session import field

    req.app.identities.unblock(field(req, "provider"), field(req, "device_hint"))
    return _json({"ok": True})


def forget_machine(req: Request) -> Response:
    """An ambient method asks for a confirmation on this machine again; its devices sign out."""
    from agentctl_core.web.routes.session import announce_revoked, field

    own = req.device.id if req.device else ""
    gone = req.app.login.forget_machine(
        field(req, "provider"), field(req, "device_hint"), keep=own, by=own
    )
    announce_revoked(req, gone)
    return _json({"ok": True, "signed_out": gone})
