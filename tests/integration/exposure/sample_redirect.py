"""A sample plugin with two sign-in methods, for tests.

`sample-sso` is a redirect provider against a fake identity provider that lives in this process:
it sends the browser to the provider's page, gets back a code, exchanges it for a signed token and
checks the token. `sample-headers` believes the user a trusted proxy names.

Feed it in with `InProcessServer(contributors=[..., CONTRIBUTOR])` or
`ACTL_CONTRIB=sample_redirect:CONTRIBUTOR`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from agentctl_core.auth.challenges import ChallengeStore
from agentctl_core.auth.types import Availability, Identity, LoginContext, Subject
from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.kernel.errors import Denied
from agentctl_core.web.http import Response

ISSUER = "https://idp.example.com"
AUDIENCE = "agentctl-core-test"
SUB = "alice"
AUTHORIZE = "/x/sample-sso/authorize"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class FakeIdp:
    """An identity provider. Tests change `claims` and `alg` to make it misbehave."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.claims: dict[str, Any] = {}
        self.alg = "RS256"
        self.codes: dict[str, tuple[str, str]] = {}

    def authorize(self, nonce: str, challenge: str) -> str:
        code = secrets.token_urlsafe(16)
        self.codes[code] = (nonce, challenge)
        return code

    def token(self, code: str, verifier: str) -> str:
        """The token endpoint: each code once, for whoever holds the PKCE verifier."""
        nonce, challenge = self.codes.pop(code, ("", ""))
        if not challenge or _b64(hashlib.sha256(verifier.encode()).digest()) != challenge:
            raise Denied("code")
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": AUDIENCE, "sub": SUB, "nonce": nonce}
        claims |= {"iat": now, "exp": now + 60, **self.claims}
        head = _b64(json.dumps({"alg": self.alg, "typ": "JWT"}).encode())
        signed = f"{head}.{_b64(json.dumps(claims).encode())}"
        return f"{signed}.{_b64(self._sign(signed.encode()))}"

    def _sign(self, data: bytes) -> bytes:
        if self.alg == "none":
            return b""
        if self.alg == "HS256":  # the classic confusion: the public key as a shared secret
            numbers = self.key.public_key().public_numbers()
            return hmac.new(str(numbers.n).encode(), data, hashlib.sha256).digest()
        return self.key.sign(data, padding.PKCS1v15(), hashes.SHA256())


class SsoProvider:
    id = "sample-sso"
    label = "Sample single sign-on"
    kind = "redirect"
    needs: frozenset[str] = frozenset()
    settings: Mapping[str, Any] = {"type": "object", "properties": {}}

    def __init__(self) -> None:
        self.idp = FakeIdp()
        self._states = ChallengeStore()

    def available(self, ctx: LoginContext) -> Availability:
        return Availability(True)

    def begin(self, ctx: LoginContext, body: Mapping[str, Any]) -> dict[str, Any]:
        purpose = body.get("purpose", "login")
        if purpose not in ("login", "step_up"):
            raise Denied("purpose")
        nonce, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(32)
        state = self._states.put(
            {
                "purpose": purpose,
                "origin": ctx.public_origin,
                "rp_id": ctx.rp_id,
                "nonce": nonce,
                "verifier": verifier,
            }
        )
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        query = urlencode({"state": state, "nonce": nonce, "code_challenge": challenge})
        return {"redirect": f"{AUTHORIZE}?{query}"}

    def verify(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity:
        record = self._states.take(
            body.get("state"),
            purpose=body.get("purpose", "login"),
            origin=ctx.public_origin,
            rp_id=ctx.rp_id,
        )
        code = body.get("code")
        if record is None or not isinstance(code, str):
            raise Denied("state")
        claims = self._check(self.idp.token(code, record["verifier"]))
        if claims.get("iss") != ISSUER or claims.get("aud") != AUDIENCE:
            raise Denied("issuer")
        if claims.get("exp", 0) <= time.time() or claims.get("nonce") != record["nonce"]:
            raise Denied("claims")
        return Identity(self.id, f"{claims['iss']} {claims['sub']}", amr=("sso",), label="SSO")

    def _check(self, token: str) -> dict[str, Any]:
        try:
            head, claims, signature = token.split(".")
            if json.loads(_unb64(head)).get("alg") != "RS256":
                raise Denied("alg")
            self.idp.key.public_key().verify(
                _unb64(signature),
                f"{head}.{claims}".encode(),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
            return json.loads(_unb64(claims))
        except (ValueError, InvalidSignature) as error:
            raise Denied("token") from error

    def enrol(self, ctx: LoginContext, body: Mapping[str, Any]) -> Subject:
        raise Denied("purpose")  # identities are added on the host

    def forget(self, subject: Subject) -> None:
        return None


class HeaderProvider:
    """The user a trusted proxy names. Core lets the header through only where it is proven."""

    id = "sample-headers"
    label = "Proxy user"
    kind = "credential"
    needs = frozenset({"listener:proxy"})
    settings: Mapping[str, Any] = {"type": "object", "properties": {}}

    def available(self, ctx: LoginContext) -> Availability:
        if ctx.trust == "proxy":
            return Availability(True)
        return Availability(False, "Only behind a trusted proxy.")

    def begin(self, ctx: LoginContext, body: Mapping[str, Any]) -> dict[str, Any]:
        return {}

    def verify(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity:
        user = ctx.headers.get("remote-user", "")
        if ctx.trust != "proxy" or not user:
            raise Denied("header")
        return Identity(self.id, user, amr=("sso",), label=user)

    def enrol(self, ctx: LoginContext, body: Mapping[str, Any]) -> Subject:
        raise Denied("purpose")

    def forget(self, subject: Subject) -> None:
        return None


class SampleSso:
    id = "sample-sso"
    owner = "sample-sso"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def __init__(self) -> None:
        self.sso = SsoProvider()

    def authorize(self, req: Any) -> Response:
        """The provider's own page: it signs its user in without asking and sends them back."""
        code = self.sso.idp.authorize(req.arg("nonce", ""), req.arg("code_challenge", ""))
        query = urlencode({"state": req.arg("state", ""), "code": code})
        location = f"/login/sample-sso/callback?{query}"
        return Response(302, content_type="text/plain", headers={"location": location})

    def register(self, api: Any) -> None:
        api.points.contribute("core.login_providers", self.sso)
        api.points.contribute("core.login_providers", HeaderProvider())
        policy = Policy(role="public", body="none")
        api.points.contribute("core.routes", Route("GET", AUTHORIZE, self.authorize, policy))


CONTRIBUTOR = SampleSso()
