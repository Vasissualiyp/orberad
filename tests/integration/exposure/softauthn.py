"""A software authenticator for tests: what a browser and a security key answer together."""

from __future__ import annotations

import secrets
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fido2.cose import ES256
from fido2.utils import sha256, websafe_encode
from fido2.webauthn import (
    AttestationObject,
    AttestedCredentialData,
    AuthenticatorData,
    CollectedClientData,
)

UP = AuthenticatorData.FLAG.UP
UV = AuthenticatorData.FLAG.UV
VERIFIED = UP | UV


class Authenticator:
    """Discoverable ES256 credentials, kept in memory."""

    def __init__(self) -> None:
        self.keys: dict[bytes, tuple[ec.EllipticCurvePrivateKey, str, str]] = {}
        self.last = b""  # the id of the credential made or used last

    def create(
        self,
        options: dict[str, Any],
        origin: str,
        *,
        flags: int = VERIFIED,
        cross_origin: bool = False,
        transports: Any = ("internal",),
        credential_id: bytes | None = None,
    ) -> dict[str, Any]:
        """The credential a browser posts after `navigator.credentials.create`."""
        public = options["publicKey"]
        key = ec.generate_private_key(ec.SECP256R1())
        ident = credential_id or secrets.token_bytes(32)
        self.keys[ident] = (key, public["user"]["id"], public["rp"]["id"])
        self.last = ident
        data = AuthenticatorData.create(
            sha256(public["rp"]["id"].encode()),
            flags | AuthenticatorData.FLAG.AT,
            0,
            AttestedCredentialData.create(
                bytes(16), ident, ES256.from_cryptography_key(key.public_key())
            ),
        )
        client = CollectedClientData.create(
            "webauthn.create", public["challenge"], origin, cross_origin
        )
        return _credential(
            ident,
            clientDataJSON=client.b64,
            attestationObject=websafe_encode(AttestationObject.create("none", data, {})),
            transports=list(transports),
        )

    def get(
        self,
        options: dict[str, Any],
        origin: str,
        *,
        counter: int = 0,
        flags: int = VERIFIED,
        cross_origin: bool = False,
        credential_id: bytes | None = None,
    ) -> dict[str, Any]:
        """The assertion a browser posts after `navigator.credentials.get`."""
        public = options["publicKey"]
        ident = credential_id or self.last
        key, user_handle, _rp_id = self.keys[ident]
        data = AuthenticatorData.create(sha256(public["rpId"].encode()), flags, counter)
        client = CollectedClientData.create(
            "webauthn.get", public["challenge"], origin, cross_origin
        )
        signature = key.sign(bytes(data) + client.hash, ec.ECDSA(hashes.SHA256()))
        return _credential(
            ident,
            clientDataJSON=client.b64,
            authenticatorData=websafe_encode(data),
            signature=websafe_encode(signature),
            userHandle=user_handle,
        )


def _credential(ident: bytes, **response: Any) -> dict[str, Any]:
    encoded = websafe_encode(ident)
    return {
        "id": encoded,
        "rawId": encoded,
        "type": "public-key",
        "response": response,
        "clientExtensionResults": {},
    }
