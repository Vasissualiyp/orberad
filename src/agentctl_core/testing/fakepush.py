"""A push service on loopback for tests, and the browser's side of Web Push decryption."""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def _crypto(name: str) -> Any:
    return importlib.import_module(f"cryptography.hazmat.primitives.{name}")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _extract(salt: bytes, secret: bytes) -> bytes:
    return hmac.new(salt, secret, hashlib.sha256).digest()


def _expand(key: bytes, info: bytes, length: int) -> bytes:
    """One round of HKDF-Expand, enough for up to 32 bytes."""
    return hmac.new(key, info + b"\x01", hashlib.sha256).digest()[:length]


def _point(public: Any) -> bytes:
    plain = _crypto("serialization")
    return public.public_bytes(plain.Encoding.X962, plain.PublicFormat.UncompressedPoint)


class FakePush:
    """Answers every POST with `status` and keeps what it was sent. A context manager."""

    def __init__(self) -> None:
        self.status = 201
        self.received: list[dict[str, Any]] = []  # {"path", "headers", "body"}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("content-length", "0")))
                headers = {k.lower(): v for k, v in self.headers.items()}
                fake.received.append({"path": self.path, "headers": headers, "body": body})
                self.send_response(fake.status)
                self.send_header("content-length", "0")
                self.end_headers()

            def log_message(self, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def endpoint(self, token: str) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/push/{token}"

    def browser_keys(self) -> tuple[bytes, str, str]:
        """(private key DER, p256dh, auth) of a new browser."""
        plain, ec = _crypto("serialization"), _crypto("asymmetric.ec")
        key = ec.generate_private_key(ec.SECP256R1())
        private = key.private_bytes(
            plain.Encoding.DER, plain.PrivateFormat.PKCS8, plain.NoEncryption()
        )
        return private, _b64(_point(key.public_key())), _b64(os.urandom(16))

    def decrypt(self, body: bytes, private_der: bytes, auth: str) -> bytes:
        """RFC 8291 with one aes128gcm record."""
        ec, aead = _crypto("asymmetric.ec"), _crypto("ciphers.aead")
        key = _crypto("serialization").load_der_private_key(private_der, None)
        salt, length = body[:16], body[20]
        sender, sealed = body[21 : 21 + length], body[21 + length :]
        curve = ec.SECP256R1()
        shared = key.exchange(
            ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(curve, sender)
        )
        info = b"WebPush: info\0" + _point(key.public_key()) + sender
        secret = _expand(_extract(_unb64(auth), shared), info, 32)
        prk = _extract(salt, secret)
        content_key = _expand(prk, b"Content-Encoding: aes128gcm\0", 16)
        nonce = _expand(prk, b"Content-Encoding: nonce\0", 12)
        padded = aead.AESGCM(content_key).decrypt(nonce, sealed, None).rstrip(b"\0")
        if not padded.endswith(b"\x02"):
            raise ValueError("the record has no last-record delimiter")
        return padded[:-1]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(5)

    def __enter__(self) -> FakePush:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
