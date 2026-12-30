"""Passkeys (WebAuthn), kept in <state>/auth/passkeys.json."""

from __future__ import annotations

import hashlib
import ipaddress
import secrets
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from agentctl_core.auth import clean_name, private_dir
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.challenges import ChallengeStore
from agentctl_core.auth.types import PURPOSES, Availability, Identity, LoginContext, Subject
from agentctl_core.kernel.clock import Clock, SystemClock, iso
from agentctl_core.kernel.errors import Denied, Refused
from agentctl_core.kernel.store import JsonStore

if TYPE_CHECKING:
    from agentctl_core.kernel.paths import Paths

MAX_PASSKEYS = 50
ID_MAX = 1024  # characters of a credential id
TRANSPORTS = ("usb", "nfc", "ble", "hybrid", "internal", "smart-card")
ALGORITHMS = (-7, -8, -257)


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]").partition("%")[0])
    except ValueError:
        return False
    return True


def _full() -> Refused:
    return Refused("bad_request", f"at most {MAX_PASSKEYS} passkeys")


def _server(ctx: LoginContext) -> Any:
    from fido2.server import Fido2Server
    from fido2.webauthn import AttestationConveyancePreference, PublicKeyCredentialRpEntity

    return Fido2Server(
        PublicKeyCredentialRpEntity(name="agentctl-core", id=ctx.rp_id),
        attestation=AttestationConveyancePreference.NONE,
        verify_origin=lambda origin: origin == ctx.public_origin,
        verify_top_origin=lambda _top: False,
        allowed_algorithms=ALGORITHMS,
    )


def _register_options(ctx: LoginContext, data: Mapping[str, Any]) -> tuple[Any, Any]:
    from fido2.utils import websafe_decode
    from fido2.webauthn import (
        PublicKeyCredentialDescriptor,
        PublicKeyCredentialType,
        PublicKeyCredentialUserEntity,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )

    here = [key for key, row in data["items"].items() if row["rp_id"] == ctx.rp_id]
    return _server(ctx).register_begin(
        PublicKeyCredentialUserEntity(
            name="owner",
            id=websafe_decode(data["user_handle"]),
            display_name="agentctl-core",
        ),
        credentials=[
            PublicKeyCredentialDescriptor(
                type=PublicKeyCredentialType.PUBLIC_KEY, id=websafe_decode(key)
            )
            for key in here
        ],
        resident_key_requirement=ResidentKeyRequirement.REQUIRED,
        user_verification=UserVerificationRequirement.REQUIRED,
    )


class PasskeyProvider:
    id = "passkey"
    label = "Passkey"
    kind = "credential"
    needs = frozenset({"secure_context"})
    settings: Mapping[str, Any] = {"type": "object", "properties": {}}

    def __init__(self, paths: Paths, clock: Clock | None = None) -> None:
        self._paths = paths
        self._clock = clock or SystemClock()
        self._challenges = ChallengeStore(clock=self._clock)
        self._audit = Audit(paths, clock=self._clock)
        self._store = JsonStore(
            paths.auth_dir / "passkeys.json",
            default=lambda: {"user_handle": None, "items": {}},
            clock=self._clock,
        )

    def available(self, ctx: LoginContext) -> Availability:
        if not ctx.secure:
            return Availability(False, "Passkeys need HTTPS, or localhost on this computer.")
        if not ctx.rp_id or _is_address(ctx.rp_id):
            parts = urlsplit(ctx.public_origin)
            port = parts.port or (443 if parts.scheme == "https" else 80)
            return Availability(
                False, f"Passkeys need a name, not an address: open http://localhost:{port}."
            )
        return Availability(True)

    def _require(self, ctx: LoginContext) -> None:
        if not self.available(ctx).ok:
            raise Denied("unavailable")

    def _user(self) -> dict[str, Any]:
        """The store with its user handle, which is made once."""
        from fido2.utils import websafe_encode

        def make(data: dict[str, Any]) -> dict[str, Any] | None:
            if data.get("user_handle"):
                return None
            return {**data, "user_handle": websafe_encode(secrets.token_bytes(16))}

        private_dir(self._paths.auth_dir)
        return self._store.update(make)

    def begin(self, ctx: LoginContext, body: Mapping[str, Any]) -> dict[str, Any]:
        from fido2.webauthn import UserVerificationRequirement

        self._require(ctx)
        purpose = body.get("purpose", "login")  # core always says; an enrolment must say so
        if purpose not in PURPOSES:
            raise Denied("purpose")
        record = {"purpose": purpose, "origin": ctx.public_origin, "rp_id": ctx.rp_id}
        if purpose == "enrol":
            data = self._user()
            if len(data["items"]) >= MAX_PASSKEYS:
                raise _full()
            options, record["state"] = _register_options(ctx, data)
            label = body.get("label")
            record["label"] = clean_name(label) if isinstance(label, str) else ""
        else:
            options, record["state"] = _server(ctx).authenticate_begin(
                None, user_verification=UserVerificationRequirement.REQUIRED
            )
        # strangers share the cap of their address among themselves, not with a signed-in owner
        client = ctx.client if purpose == "login" else ""
        return {"attempt": self._challenges.put(record, client=client), **dict(options)}

    def _take(self, ctx: LoginContext, body: Mapping[str, Any], purpose: str) -> dict[str, Any]:
        """The ceremony this answers. It is used up even when the answer turns out to be bad."""
        record = self._challenges.take(
            body.get("attempt"), purpose=purpose, origin=ctx.public_origin, rp_id=ctx.rp_id
        )
        if record is None:
            raise Denied("challenge")
        return record

    def verify(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity:
        from fido2.utils import websafe_decode
        from fido2.webauthn import AttestedCredentialData, AuthenticatorData

        purpose = body.get("purpose", "login")
        if purpose not in ("login", "step_up"):
            raise Denied("purpose")
        record = self._take(ctx, body, purpose)
        self._require(ctx)
        credential = _mapping(body.get("credential"))
        key = credential.get("rawId")
        data = self._store.read()
        row = data["items"].get(key) if isinstance(key, str) and len(key) <= ID_MAX else None
        if row is None or row["rp_id"] != ctx.rp_id:
            raise Denied("unknown")
        response = _mapping(credential.get("response"))
        if response.get("userHandle") != data["user_handle"] or not data["user_handle"]:
            raise Denied("user")
        try:
            _server(ctx).authenticate_complete(
                record["state"],
                [AttestedCredentialData(websafe_decode(row["public"]))],
                credential,
            )
            counter = AuthenticatorData(websafe_decode(response["authenticatorData"])).counter
        except Exception as error:  # whatever a client's bytes make the parser raise
            raise Denied("assertion") from error
        self._used(ctx, key, counter)
        return Identity(self.id, key, amr=(self.id,), label=row["label"])

    def _used(self, ctx: LoginContext, key: str, counter: int) -> None:
        """Record the use. A counter going back is noted, not refused: synced keys do it."""
        before = 0

        def apply(data: dict[str, Any]) -> dict[str, Any]:
            nonlocal before
            row = data["items"].get(key)
            if row is None:  # removed meanwhile
                raise Denied("unknown")
            before = row["counter"]
            row["counter"] = max(before, counter)
            row["last_used"] = iso(self._clock.now())
            return data

        self._store.update(apply)
        if before > 0 and counter <= before:
            self._audit.write(
                "passkey.counter",
                result="error",
                address=ctx.client,
                target=_short_id(key),
                args={"stored": before, "received": counter},
            )

    def enrol(self, ctx: LoginContext, body: Mapping[str, Any]) -> Subject:
        from fido2.utils import websafe_encode

        record = self._take(ctx, body, "enrol")
        self._require(ctx)
        credential = _mapping(body.get("credential"))
        try:
            made = _server(ctx).register_complete(record["state"], credential)
            if not made.is_user_verified():
                raise ValueError("the user was not verified")
            key = websafe_encode(made.credential_data.credential_id)
            public = websafe_encode(bytes(made.credential_data))
        except Exception as error:
            raise Denied("registration") from error
        if len(key) > ID_MAX:
            raise Denied("registration")
        offered = _mapping(credential.get("response")).get("transports")
        offered = offered if isinstance(offered, list) else []
        given = body.get("label")
        label = (clean_name(given) if isinstance(given, str) else "") or record["label"]
        row = {
            "public": public,
            "counter": made.counter,
            "rp_id": ctx.rp_id,
            "label": label,
            "transports": [t for t in TRANSPORTS if t in offered][:6],
            "created": iso(self._clock.now()),
            "last_used": None,
        }

        def add(data: dict[str, Any]) -> dict[str, Any]:
            if key in data["items"]:
                raise Denied("exists")
            if len(data["items"]) >= MAX_PASSKEYS:
                raise _full()
            row["label"] = row["label"] or f"Passkey {len(data['items']) + 1}"
            data["items"][key] = row
            return data

        private_dir(self._paths.auth_dir)
        self._store.update(add)
        return Subject(self.id, key, row["label"])

    def forget(self, subject: Subject) -> None:
        def drop(data: dict[str, Any]) -> dict[str, Any] | None:
            return data if data["items"].pop(subject.subject, None) else None

        private_dir(self._paths.auth_dir)
        self._store.update(drop)

    def passkeys(self) -> list[dict[str, Any]]:
        """The stored rows without the key bytes, each with "id" (8 hex) and "subject"."""
        return [
            {
                "id": _short_id(key),
                "subject": key,
                **{name: value for name, value in row.items() if name != "public"},
            }
            for key, row in self._store.read()["items"].items()
        ]


def _short_id(key: str) -> str:
    from fido2.utils import websafe_decode

    return hashlib.sha256(websafe_decode(key)).hexdigest()[:8]
