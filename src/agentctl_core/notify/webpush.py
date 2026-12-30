"""Web Push: the server's key (RFC 8292), payload encryption (RFC 8291) and one send.

`cryptography` is imported inside the functions, so everything else works without it.
"""

from __future__ import annotations

import base64
import json
import os
import re
import struct
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from agentctl_core.notify import kinds, send

if TYPE_CHECKING:
    from agentctl_core.notify.store import PushStore

RECORD_SIZE = 4096
MAX_PLAINTEXT = 3000
JWT_LIFE_S = 12 * 3600
PLACEHOLDER_SUBJECT = "mailto:push@example.com"
# The subject of the VAPID tokens; set from the configuration when the program boots.
subject = PLACEHOLDER_SUBJECT


def subject_of(configured: Any, public_url: Any) -> str:
    """`notify.subject`, else an https `web.public_url`, else a placeholder."""
    if isinstance(configured, str) and configured:
        return configured
    if isinstance(public_url, str) and public_url.startswith("https://"):
        return public_url
    return PLACEHOLDER_SUBJECT


def available() -> bool:
    try:
        import cryptography.hazmat.primitives.asymmetric.ec
        import cryptography.hazmat.primitives.ciphers.aead  # noqa: F401
    except ImportError:
        return False
    return True


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    if not isinstance(text, str) or len(text) > 200 or not re.fullmatch(r"[\w-]+={0,2}", text):
        raise ValueError("not base64url")
    bare = text.rstrip("=")
    return base64.urlsafe_b64decode(bare + "=" * (-len(bare) % 4))


def _point(public_key: Any) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def generate_key() -> tuple[bytes, str]:
    """A new P-256 key: (private as PKCS8 DER, public point as base64url)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return private, _b64(_point(key.public_key()))


def _load(private_der: bytes) -> Any:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = serialization.load_der_private_key(private_der, None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise ValueError("not a P-256 key")
    return key


def public_of(private_der: bytes) -> str:
    """The public point of a stored key; ValueError when it is not a P-256 key."""
    return _b64(_point(_load(private_der).public_key()))


def _subscription_keys(p256dh: str, auth: str) -> tuple[Any, bytes, bytes]:
    from cryptography.hazmat.primitives.asymmetric import ec

    point, secret = _unb64(p256dh), _unb64(auth)
    if len(point) != 65 or point[0] != 4:
        raise ValueError("p256dh is not an uncompressed P-256 point")
    if len(secret) != 16:
        raise ValueError("auth is not 16 bytes")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point), point, secret


def check_keys(p256dh: str, auth: str) -> None:
    _subscription_keys(p256dh, auth)


def encrypt(
    plaintext: bytes,
    p256dh: str,
    auth: str,
    *,
    salt: bytes | None = None,
    server_private: bytes | None = None,
) -> bytes:
    """The body of one push (RFC 8291, aes128gcm), as one record. `salt` and `server_private`
    (the 32-byte scalar of the sender's key) are random unless a test gives them."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    if len(plaintext) > MAX_PLAINTEXT:
        raise ValueError("payload too large")
    receiver, receiver_point, secret = _subscription_keys(p256dh, auth)
    if server_private is None:
        sender = ec.generate_private_key(ec.SECP256R1())
    else:
        sender = ec.derive_private_key(int.from_bytes(server_private, "big"), ec.SECP256R1())
    sender_point = _point(sender.public_key())
    salt = os.urandom(16) if salt is None else salt

    def derive(key: bytes, salted: bytes, info: bytes, length: int) -> bytes:
        return HKDF(hashes.SHA256(), length, salted, info).derive(key)

    shared = sender.exchange(ec.ECDH(), receiver)
    info = b"WebPush: info\0" + receiver_point + sender_point
    material = derive(shared, secret, info, 32)
    content_key = derive(material, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(material, salt, b"Content-Encoding: nonce\0", 12)
    sealed = AESGCM(content_key).encrypt(nonce, plaintext + b"\x02", None)
    header = salt + struct.pack(">IB", RECORD_SIZE, len(sender_point)) + sender_point
    return header + sealed


def vapid_auth(endpoint: str, private_der: bytes, public_b64: str, subject: str, now: float) -> str:
    """The Authorization header for one push service."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    url = urlsplit(endpoint)
    claims = {"aud": f"{url.scheme}://{url.netloc.lower()}", "exp": int(now) + JWT_LIFE_S}
    claims["sub"] = subject
    signed = ".".join(
        _b64(json.dumps(part, separators=(",", ":")).encode())
        for part in ({"typ": "JWT", "alg": "ES256"}, claims)
    )
    r, s = decode_dss_signature(_load(private_der).sign(signed.encode(), ec.ECDSA(hashes.SHA256())))
    signature = _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={signed}.{signature}, k={public_b64}"


def payload(note: dict[str, Any], *, show_text: bool) -> bytes:
    """What the worker gets; the agent's own words only for a device that asked for them."""
    body = {"v": 1}
    for name in ("id", "kind", "title", "text", "url", "tag", "since", "count"):
        body[name] = note.get(name)
    body["actions"] = kinds.actions(note["kind"])
    if show_text and note.get("detail"):
        body["detail"] = note["detail"]
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(errors="replace")


def push(
    store: PushStore,
    device: str,
    note: dict[str, Any],
    *,
    ttl: int,
    urgency: str,
    topic: str,
    post: Callable[..., int | None] | None = None,
) -> int | None:
    """One note to one device; the push service's status, booked in the store. None when there
    is nothing to send to, or the send failed."""
    if not available():
        return None
    private, public = store.vapid()
    sub = store.subscription(device)
    if sub is None:
        return None
    endpoint = sub["endpoint"]
    status = None
    try:
        data = payload(note, show_text=store.settings(device)["show_text"])
        body = encrypt(data, sub["p256dh"], sub["auth"])
        headers = {
            "Authorization": vapid_auth(endpoint, private, public, subject, store.now()),
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": str(ttl),
            "Urgency": urgency,
        }
        short = re.sub(r"[^A-Za-z0-9_-]", "", topic)[:32]
        if short:
            headers["Topic"] = short
        if post is None:
            status = send.post(endpoint, body, headers, allow_loopback=send.loopback_allowed())
        else:
            status = post(endpoint, body, headers)
    except Exception as error:  # a transport failure or unusable keys is booked, never raised
        send.log_failure(device, error)
    store.record(device, status, endpoint=endpoint)
    return status
