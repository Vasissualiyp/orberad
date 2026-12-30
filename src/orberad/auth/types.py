from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class Identity:
    """What a provider proved. Core alone decides whether it is the owner (10.4)."""

    provider: str  # provider id
    subject: str  # stable id at that provider (iss + sub, tailnet user id); never a display name
    amr: tuple[str, ...] = ()  # methods used: "pair" "passkey" "pwd" "otp" "tailscale" "sso"
    # stable id of the device when the provider knows one (ambient methods)
    device_hint: str | None = None
    label: str = ""  # display only


@dataclass(frozen=True)
class Subject:
    provider: str
    subject: str
    label: str = ""


@dataclass(frozen=True)
class Availability:
    ok: bool
    reason: str = ""  # shown to the owner when not ok


@dataclass(frozen=True)
class LoginContext:
    public_origin: str  # "http://localhost:8790", "https://agents.example.com"
    secure: bool  # the browser has a secure context (https or localhost)
    rp_id: str  # WebAuthn RP ID: host of public_origin, or "localhost"
    listener: str  # listener tag
    trust: str  # "none" | "tailscale" | "proxy"
    client: str  # client address as the pipeline determined it
    user_agent: str = ""
    exposure: str = "local"  # "local" | "tailnet" | "lan" | "public"
    instance: str = ""
    # lower-case names; identity headers only on trusted listeners
    headers: Mapping[str, str] = field(default_factory=dict)
    # the client's port when the listener sees the peer itself (direct Tailscale path); else 0
    client_port: int = 0


@dataclass(frozen=True)
class Device:
    """A device session as shown to the owner. The token hash is kept in the store, never in this
    object."""

    id: str  # 8 hex
    name: str
    role: str  # "owner" | "viewer"
    method: str  # "pair" or a provider id
    created: str
    last_seen: str
    expires_at: str  # absolute expiry
    last_address: str = ""
    ua: str = ""
    subject: str = ""  # provider subject when the method is a provider
    device_hint: str | None = None
    revoked_at: str | None = None
    revoked_reason: str | None = None
    x: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PairCode:
    code: str  # 8 symbols of PAIR_ALPHABET; shown once, never stored
    expires_at: float
    name: str
    role: str


@dataclass(frozen=True)
class PairGrant:
    name: str
    role: str
    by: str | None = None  # device id that created the code


PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

PURPOSES = ("login", "enrol", "step_up")


class LoginProvider(Protocol):
    """A login method other than pairing, contributed to core.login_providers. A provider cannot set
    cookies, create sessions, choose a role, decide that a subject is the owner, or read another
    provider's secrets."""

    id: str
    label: str
    kind: Literal["code", "credential", "ambient", "redirect"]
    needs: frozenset[str]  # "secure_context", "public_url", "listener:<trust>"
    settings: Mapping[str, Any]  # JSON schema of its settings

    def available(self, ctx: LoginContext) -> Availability: ...

    def begin(self, ctx: LoginContext, body: Mapping[str, Any]) -> dict[str, Any]: ...

    # raises Denied(code)
    def verify(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity: ...

    def enrol(self, ctx: LoginContext, body: Mapping[str, Any]) -> Subject: ...

    def forget(self, subject: Subject) -> None: ...
