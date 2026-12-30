"""The one place that turns a pairing code or a proven identity into a device session."""

from __future__ import annotations

import secrets
from collections.abc import Container, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import CHANNEL, clean_name
from agentctl_core.auth.exposure import Enrolled
from agentctl_core.auth.pairing import DEFAULT_NAME
from agentctl_core.auth.types import (
    PURPOSES,
    Device,
    Identity,
    LoginContext,
    LoginProvider,
    Subject,
)
from agentctl_core.kernel import log
from agentctl_core.kernel.errors import Denied, NotFound, RateLimited
from agentctl_core.model.types import Actor

if TYPE_CHECKING:
    from agentctl_core.auth.audit import Audit
    from agentctl_core.auth.identities import Identities
    from agentctl_core.auth.pairing import Pairing
    from agentctl_core.auth.sessions import SessionStore
    from agentctl_core.auth.stepup import StepUp

PAIR = "pair"
PASSKEY = "passkey"
PW_ID = "password"  # the provider id
OWNER_SUBJECT = "owner"  # there is one password, the owner's
NEW_MACHINE = "new_machine"  # an ambient login from a machine the owner has not confirmed
PLAIN_LIFETIME = 86400.0  # a session that travels over plain HTTP


def configured(provider: object) -> bool:
    """False only when the provider itself says that its settings cannot work (`configured`, an
    optional attribute or method). Anything else, a failing answer too, counts as working: a
    passing fault must not shut the owner out."""
    try:
        found = getattr(provider, "configured", True)
        return (found() if callable(found) else found) is not False
    except Exception:
        log.get("auth").exception("login provider %s failed", getattr(provider, "id", "?"))
        return True


def counted_as(provider: object) -> str | None:
    """Which count of Enrolled a listed identity of this provider adds to: "sso" for a redirect
    provider or one that sets `sso = True` (single sign-on in front, such as a proxy login),
    "identities" for another ambient one, else None. None too when it is not `configured`."""
    if not configured(provider):
        return None
    kind = getattr(provider, "kind", None)
    if kind == "redirect" or getattr(provider, "sso", False) is True:
        return "sso"
    return "identities" if kind == "ambient" else None


def _body(body: object) -> dict[str, Any]:
    return dict(body) if isinstance(body, Mapping) else {}


def named_method(value: object) -> str | None:
    """The "confirm_method" of a request body."""
    return value if isinstance(value, str) else None


class LoginService:
    def __init__(
        self,
        sessions: SessionStore,
        pairing: Pairing,
        identities: Identities,
        audit: Audit,
        providers: Sequence[LoginProvider] = (),
        *,
        stepup: StepUp | None = None,
        config: Any = None,  # answers get("login.<provider>.confirm_new_machines")
    ) -> None:
        self._sessions = sessions
        self._pairing = pairing
        self._identities = identities
        self._audit = audit
        self._stepup = stepup
        self._config = config
        self._providers: dict[str, LoginProvider] = {}
        for provider in providers:
            # a provider called "channel:..." would make sessions that count as linked chats
            taken = provider.id == PAIR or provider.id.startswith(CHANNEL)
            if taken or provider.id in self._providers:
                raise ValueError(f"login provider id {provider.id!r} is taken")
            self._providers[provider.id] = provider

    def methods(self, ctx: LoginContext, *, signed_out: bool = False) -> list[dict[str, Any]]:
        """What the login page offers, pairing first. Pairing never tells that it is locked."""
        first = {"id": PAIR, "label": "Pairing code", "kind": "code", "ok": True, "reason": ""}
        found = [{**first, "enrolled": True}]
        for provider in self._providers.values():
            try:
                state = provider.available(ctx)
                ok, reason = state.ok, state.reason
                enrolled = self._is_enrolled(provider, ctx)
            except Exception:
                log.get("auth").exception("login provider %s failed", provider.id)
                ok, reason = False, "this login method is broken; see the log"
                enrolled = False
            entry = {
                "id": provider.id,
                "label": provider.label,
                "kind": provider.kind,
                "ok": ok,
                "reason": reason,
                "enrolled": enrolled,
            }
            if provider.id == PW_ID:
                entry["totp"] = enrolled and bool(self._password().get("totp"))
            if provider.kind == "ambient":
                entry["auto"] = not signed_out
            if not enrolled and self._identities.offered(provider.id):
                # `actl web login try`: a button to press, and nobody is let in
                entry |= {"offered": True} | ({"auto": False} if "auto" in entry else {})
            found.append(entry)
        return found

    def _passkeys(self) -> list[dict[str, Any]]:
        provider = self._providers.get(PASSKEY)
        return provider.passkeys() if provider else []  # type: ignore[attr-defined]

    def _password(self) -> dict[str, Any]:
        provider = self._providers.get(PW_ID)
        return provider.state() if provider else {}  # type: ignore[attr-defined]

    def _is_enrolled(self, provider: LoginProvider, ctx: LoginContext) -> bool:
        if provider.id == PASSKEY:
            return any(row["rp_id"] == ctx.rp_id for row in self._passkeys())
        if provider.id == PW_ID:
            return bool(self._password().get("set"))
        return any(e.get("provider") == provider.id for e in self._identities.list()["items"])

    def _note(
        self,
        action: str,
        ctx: LoginContext,
        *,
        device: Device | None = None,
        code: str | None = None,
        args: dict[str, Any] | None = None,
    ) -> None:
        self._audit.write(
            action,
            result="denied" if code else "ok",
            actor=Actor(surface="web", device=device.id if device else None),
            device_name=device.name if device else None,
            address=ctx.client,
            target=device.id if device else None,
            args=args,
            code=code,
        )

    def _confirms(self, provider: LoginProvider | None) -> bool:
        """Whether an ambient login from a machine not seen before needs the owner's word."""
        if provider is None or provider.kind != "ambient":
            return False
        if self._config is None:
            return True
        return self._config.get(f"login.{provider.id}.confirm_new_machines", True) is not False

    def _welcome(self, identity: Identity) -> bool:
        needs_word = self._confirms(self._providers.get(identity.provider))
        return not needs_word or self._identities.knows(identity)

    def _ambient(self, ctx: LoginContext, only: str | None = None) -> Identity | None:
        """The listed identity an ambient method (`only` that one) sees at this request, on a
        machine it can name."""
        for provider in self._providers.values():
            if only is not None and provider.id != only:
                continue
            if not self._confirms(provider) or not self._usable(provider, ctx):
                continue
            try:
                found = provider.verify(ctx, {"purpose": "login"})
            except (Denied, RateLimited):
                continue
            except Exception:  # a code from the host must work whatever a plugin does
                log.get("auth").exception("login provider %s failed", provider.id)
                continue
            if (
                found.provider == provider.id
                and found.device_hint
                and self._identities.match(found)
            ):
                return found
        return None

    def _confirm_machine(
        self, ctx: LoginContext, by: str, name: str = "", *, method: str | None = None
    ) -> tuple[str, Device] | None:
        """The owner just proved who they are and asked to remember this machine: from now on its
        ambient method signs in by itself, as it does here. None where there is nothing to
        remember; the caller then goes on as if it had not been asked."""
        found = self._ambient(ctx, method)
        if found is None:
            return None
        self._identities.remember(found, by=by)
        args = {"provider": found.provider, "device_hint": found.device_hint, "by": by}
        self._note("login.machine", ctx, args={**args, "label": found.label})
        named = name or found.label or found.provider
        try:
            token, device = self.complete(found, ctx, provider=found.provider, name=named)
        except Denied:  # unlisted or blocked meanwhile: the proof the caller has still counts
            return None
        self._prove(device, by)
        return token, device

    def forget_machine(
        self, provider_id: str, device_hint: str, *, keep: str | None = None, by: str
    ) -> list[Device]:
        """The machine has to be confirmed again; its devices but `keep` are signed out."""
        if not self._identities.forget_machine(provider_id, device_hint):
            raise NotFound("no such machine")
        gone = [
            self._sessions.revoke(d.id, reason="manual")
            for d in self._sessions.devices()
            if (d.method, d.device_hint) == (provider_id, device_hint) and d.id != keep
        ]
        self._forget(gone)
        args = {"provider": provider_id, "device_hint": device_hint, "signed_out": len(gone)}
        self._changed("login.machine_forget", by, None, args)
        return gone

    def pair(
        self,
        code: str,
        ctx: LoginContext,
        *,
        name: str | None = None,
        confirm_machine: bool = False,
        confirm_method: str | None = None,
    ) -> tuple[str, Device]:
        """Redeem a pairing code. Whoever can create one has a shell here, so it is the owner's.
        `confirm_machine`: an owner's code also confirms this machine for its ambient method,
        the one that `confirm_method` names when it is given."""
        locked = self._pairing.status()["locked"]
        grant = self._pairing.redeem(code)
        if grant is None:
            self._note(PAIR, ctx, code="locked" if locked else "bad_code")
            raise Denied("bad_code")
        if confirm_machine and grant.role == "owner":
            given = "" if grant.name == DEFAULT_NAME else grant.name
            if done := self._confirm_machine(ctx, PAIR, given, method=confirm_method):
                return done
        identity = Identity(PAIR, f"{PAIR}:{secrets.token_hex(8)}", amr=(PAIR,))
        # A name given with the code is the owner's; the browser's own guess only fills a gap.
        if grant.name == DEFAULT_NAME:
            grant = replace(grant, name=clean_name(name) or grant.name)
        token, device = self._sessions.issue(
            identity,
            name=grant.name,
            role=grant.role,
            method=PAIR,
            address=ctx.client,
            ua=ctx.user_agent,
            lifetime=None if ctx.secure else PLAIN_LIFETIME,
        )
        self._prove(device, PAIR)
        self._note(PAIR, ctx, device=device, args={"role": grant.role, "by": grant.by})
        return token, device

    def complete(
        self, identity: Identity, ctx: LoginContext, *, provider: str, name: str
    ) -> tuple[str, Device]:
        """A session for an identity that `provider` proved, if the owner listed it."""
        args = {
            "provider": identity.provider,
            "subject": identity.subject,
            "label": identity.label,
        }
        # A provider speaks for itself only, and "pair" is core's own method.
        if identity.provider != provider or provider == PAIR:
            self._note("login", ctx, code="not_owner", args={**args, "called": provider})
            raise Denied("not_owner")
        if not self._identities.match(identity):
            self._note("login", ctx, code="not_owner", args=args)
            raise Denied("not_owner")
        if not self._welcome(identity):
            self._note("login", ctx, code=NEW_MACHINE, args=args)
            raise Denied(NEW_MACHINE)
        token, device = self._sessions.issue(
            identity,
            name=name,
            role="owner",
            method=identity.provider,
            address=ctx.client,
            ua=ctx.user_agent,
            lifetime=None if ctx.secure else PLAIN_LIFETIME,
        )
        # removed, blocked or forgotten while we issued it
        if not (self._identities.match(identity) and self._welcome(identity)):
            self._sessions.revoke(device.id, reason="not_owner")
            self._note("login", ctx, code="not_owner", args=args)
            raise Denied("not_owner")
        self._note("login", ctx, device=device, args=args)
        return token, device

    def provider(self, provider_id: str) -> LoginProvider:
        """The registered provider of that id; NotFound."""
        found = self._providers.get(provider_id)
        if found is None:
            raise NotFound("no such login method")
        return found

    def _usable(self, provider: LoginProvider, ctx: LoginContext) -> bool:
        try:
            return provider.available(ctx).ok
        except Exception:
            log.get("auth").exception("login provider %s failed", provider.id)
            return False

    def _require(self, provider: LoginProvider, ctx: LoginContext, purpose: str) -> None:
        """Denied unless the method may be used here. An enrolment only needs a safe page: what
        is being enrolled is not there yet."""
        if purpose == "enrol":
            ok = ctx.secure or "secure_context" not in provider.needs
        else:
            ok = self._usable(provider, ctx)
        if not ok:
            raise Denied("unavailable")

    def _prove(self, device: Device, method: str) -> None:
        if self._stepup is not None:
            self._stepup.prove(device.id, method)

    def begin(
        self, provider_id: str, ctx: LoginContext, body: Mapping[str, Any], *, purpose: str
    ) -> dict[str, Any]:
        provider = self.provider(provider_id)
        if purpose not in PURPOSES:
            raise Denied("purpose")
        self._require(provider, ctx, purpose)
        return provider.begin(ctx, {**_body(body), "purpose": purpose})

    def login(
        self, provider_id: str, ctx: LoginContext, body: Mapping[str, Any]
    ) -> tuple[str, Device]:
        """Verify and complete. A "name" in the body is the browser's own name for the device; it
        names the device unless the login is ambient, where the provider names the machine. A true
        "confirm_machine" beside a passkey, or a password with its authenticator code, also
        confirms this machine for its ambient method ("confirm_method", when that is given)."""
        provider = self.provider(provider_id)
        fields = dict(_body(body))
        browser = fields.pop("name", None)
        confirm = fields.pop("confirm_machine", None) is True
        method = named_method(fields.pop("confirm_method", None))
        try:
            self._require(provider, ctx, "login")
            identity = provider.verify(ctx, {**fields, "purpose": "login"})
        except (Denied, RateLimited) as refusal:
            self._note("login", ctx, code=refusal.code, args={"provider": provider_id})
            raise
        strong = provider_id == PASSKEY or (provider_id == PW_ID and set(identity.amr) - {"pwd"})
        owner = identity.provider == provider_id and self._identities.match(identity)
        confirm = confirm and strong and owner
        if confirm and (done := self._confirm_machine(ctx, provider_id, method=method)):
            return done
        name = identity.label or provider.label
        if provider.kind != "ambient" and isinstance(browser, str):
            name = clean_name(browser) or name
        token, device = self.complete(identity, ctx, provider=provider_id, name=name)
        if provider.kind != "ambient":  # an ambient login shows no one at the keyboard
            self._prove(device, provider_id)
        return token, device

    def step_up(
        self, device: Device, method: str, ctx: LoginContext, body: Mapping[str, Any]
    ) -> float:
        """The end of the proof (epoch seconds); raises Denied."""
        try:
            self._check_proof(device, method, ctx, _body(body))
        except (Denied, RateLimited) as refusal:
            args = {"method": method}
            self._note("login.step_up", ctx, device=device, code=refusal.code, args=args)
            raise
        assert self._stepup is not None  # _check_proof refuses without it
        return self._stepup.prove(device.id, method)

    def _check_proof(
        self, device: Device, method: str, ctx: LoginContext, body: dict[str, Any]
    ) -> None:
        if self._stepup is None:
            raise Denied("unavailable")
        if device.role != "owner":
            raise Denied("viewer")
        if method == "code":
            code = body.get("code")
            if not isinstance(code, str) or not self._stepup.redeem(code):
                raise Denied("bad_code")
            return
        provider = self._providers.get(method)
        if provider is None or provider.kind == "ambient":
            raise Denied("method")
        self._require(provider, ctx, "step_up")
        identity = provider.verify(ctx, {**body, "purpose": "step_up"})
        if identity.provider != method or not self._identities.match(identity):
            raise Denied("not_owner")

    def step_up_methods(self, ctx: LoginContext) -> list[str]:
        """A subset of ["passkey", "password", "code"], in that order."""
        found = []
        for method in (PASSKEY, PW_ID):
            provider = self._providers.get(method)
            if provider and self._usable(provider, ctx) and self._is_enrolled(provider, ctx):
                found.append(method)
        return [*found, "code"]

    def enrol(
        self, provider_id: str, ctx: LoginContext, body: Mapping[str, Any], *, by: str
    ) -> Subject:
        """Finish an enrolment and list what it made as the owner's."""
        provider = self.provider(provider_id)
        self._require(provider, ctx, "enrol")
        subject = provider.enrol(ctx, _body(body))
        if subject.provider != provider_id or not subject.subject:
            raise Denied("not_owner")
        self._identities.add(provider_id, subject.subject, label=subject.label, by=by)
        args = {"provider": provider_id, "subject": subject.subject, "label": subject.label}
        self._changed("login.enrol", by, ctx.client, args)
        return subject

    def remove(
        self, provider_id: str, subject: str, *, keep: str | None = None, by: str
    ) -> list[Device]:
        """Remove a sign-in method and sign out the devices that used it, but `keep`. Whether
        another method remains is the caller's question."""
        provider = self._providers.get(provider_id)
        if provider_id == PW_ID:
            subject = OWNER_SUBJECT
        listed = any(
            (e.get("provider"), e.get("subject")) == (provider_id, subject)
            for e in self._identities.list()["items"]
        )
        if provider is None and not listed:  # a plugin that is gone can still be unlisted
            raise NotFound("no such login method")
        # Unlisted first: a login that is running now gets no session, or is signed out below.
        self._identities.remove(provider_id, subject)
        if provider is not None:
            provider.forget(Subject(provider_id, subject))
        whole = provider_id == PW_ID
        gone = self.revoke_method(provider_id, None if whole else subject, keep=keep)
        args = {"provider": provider_id, "subject": subject, "signed_out": len(gone)}
        self._changed("login.remove", by, None, args)
        return gone

    def _changed(self, action: str, by: str, address: str | None, args: dict[str, Any]) -> None:
        cli = by == "cli"
        actor = Actor(surface="cli" if cli else "web", device=None if cli else by)
        self._audit.write(action, result="ok", actor=actor, address=address, args=args)

    def enrolled(self) -> Enrolled:
        """What the exposure check counts."""
        self._sessions.sweep()
        counts = {provider.id: counted_as(provider) for provider in self._providers.values()}
        items = self._identities.list()["items"]
        listed = [counts.get(e.get("provider")) for e in items]
        for name in {e.get("provider") for e in items}:
            if name in self._providers and not configured(self._providers[name]):
                log.get("auth").warning("%s does not count: its settings do not work", name)
        password = self._password()
        return Enrolled(
            passkey_rp_ids=tuple(row["rp_id"] for row in self._passkeys()),
            password=bool(password.get("set")),
            totp=bool(password.get("totp")),
            identities=listed.count("identities"),
            sso=listed.count("sso"),
            owner_devices=sum(  # a linked chat signs nobody in
                d.role == "owner" and not d.method.startswith(CHANNEL)
                for d in self._sessions.devices()
            ),
        )

    def logout(self, device_id: str) -> Device:
        """Revoke with reason "logout"; never blocks a device hint. Codes it made to pair another
        device go on working."""
        device = self._sessions.revoke(device_id, reason="logout")
        self._forget([device], codes=False)
        return device

    def ended_with(self, device_id: str, *, keep: str | None = None) -> list[str]:
        """The ids of the active devices that `revoke` would end: this one first, then every other
        session of the same machine but `keep`, when an ambient method knows the machine."""
        devices = self._sessions.devices()
        named = next((d for d in devices if d.id == device_id), None)
        if named is None:
            return []
        same = (named.method, named.device_hint)
        others = [
            d.id
            for d in devices
            if self._names_machine(named)
            and (d.method, d.device_hint) == same
            and d.id not in (device_id, keep)
        ]
        return [device_id, *others]

    def revoke(
        self, device_id: str, *, reason: str = "manual", keep: str | None = None
    ) -> list[Device]:
        """Revoke a device and keep an ambient one from logging straight back in, unless it is
        the machine that device `keep` (the caller) signed in from. The other sessions of an
        ambient device's machine end with it, but `keep`. Returns the revoked, this one first."""
        devices = self._sessions.devices()
        kept = {(d.method, d.device_hint) for d in devices if d.id == keep and keep != device_id}
        # Block first: the device must not slip back in between.
        self._block([d for d in devices if d.id == device_id], kept)
        active = any(d.id == device_id for d in devices)
        device = self._sessions.revoke(device_id, reason=reason)
        gone = [device]
        if active and self._names_machine(device):
            method, hint = device.method, device.device_hint
            gone += self._sessions.revoke_where(
                method=method, device_hint=hint, keep=keep, reason=reason
            )
        self._forget(gone)
        return gone

    def revoke_method(
        self, method: str, subject: str | None = None, *, keep: str | None = None
    ) -> list[Device]:
        """End the sessions of a sign-in method (and subject) that changed or went, but `keep`."""
        gone = self._sessions.revoke_where(method=method, subject=subject, keep=keep)
        self._forget(gone)
        return gone

    def revoke_all(self, *, keep: str | None = None, reason: str = "mass") -> list[Device]:
        """Revoke every device but `keep`, and keep the ambient ones from logging back in."""
        devices = self._sessions.devices()
        kept = {(d.method, d.device_hint) for d in devices if d.id == keep}
        self._block([d for d in devices if d.id != keep], kept)
        gone = self._sessions.revoke_all(keep=keep, reason=reason)
        known = {d.id for d in devices}
        self._block([d for d in gone if d.id not in known], kept)  # logged in meanwhile
        self._forget(gone)
        return gone

    def _forget(self, devices: list[Device], *, codes: bool = True) -> None:
        """A revoked device keeps no proof, and no pairing code to come back with."""
        if codes and devices:
            self._pairing.cancel({device.id for device in devices})
        if self._stepup is not None:
            for device in devices:
                self._stepup.forget(device.id)

    def _block(self, devices: list[Device], kept: Container[tuple[str, str]] = ()) -> None:
        """Block the hints of ambient devices, except those a kept device logs in with."""
        for device in devices:
            hint = device.device_hint
            if hint and self._names_machine(device) and (device.method, hint) not in kept:
                self._identities.block(device.method, hint, label=device.name)

    def _names_machine(self, device: Device) -> bool:
        """Whether an ambient method knows the machine of this device. A process without the
        provider (the command line) cannot ask its kind; only ambient providers know hints."""
        provider = self._providers.get(device.method)
        return bool(device.device_hint) and (provider is None or provider.kind == "ambient")
