"""Payload encryption, the VAPID token, one send and the contributor."""

from __future__ import annotations

import base64
import json
import struct
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from agentctl_core import builtin
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.paths import Paths
from agentctl_core.notify import send, webpush
from agentctl_core.notify.store import PushStore

# The worked example of RFC 8291, section 5 and appendix A.
PLAIN = b"When I grow up, I want to be a watermelon"
AS_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
UA_PUBLIC = (
    "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
)
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
BODY = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAm"
    "S6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_"
    "Qulcy4a-fN"
)
ENDPOINT = "https://push.example.com/send/abc"


def raw(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def point(key) -> bytes:
    encoding = serialization.Encoding.X962
    return key.public_bytes(encoding, serialization.PublicFormat.UncompressedPoint)


def browser() -> tuple[ec.EllipticCurvePrivateKey, str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    return key, b64(point(key.public_key())), b64(bytes(range(16)))


def decrypt(body: bytes, key, auth: str) -> bytes:
    salt, size, length = body[:16], *struct.unpack(">IB", body[16:21])
    sender = body[21 : 21 + length]
    assert size == 4096
    shared = key.exchange(
        ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender)
    )

    def derive(material: bytes, salted: bytes, info: bytes, count: int) -> bytes:
        return HKDF(hashes.SHA256(), count, salted, info).derive(material)

    info = b"WebPush: info\0" + point(key.public_key()) + sender
    material = derive(shared, raw(auth), info, 32)
    content = derive(material, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(material, salt, b"Content-Encoding: nonce\0", 12)
    plain = AESGCM(content).decrypt(nonce, body[21 + length :], None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


def note(**over) -> dict:
    fields = {
        "id": "n-1",
        "kind": "question",
        "title": "alice-api asked a question",
        "text": "web/api",
        "url": "/app/agents/box1/c-1",
        "tag": "a-0011223344556677",
        "since": "2030-01-01T00:00:00+00:00",
        "count": 1,
        "detail": "which port?",
        "ref": "box1/c-1",
        "place": "web/api",
        "exclude": "d9",
    }
    return {**fields, **over}


def test_the_example_of_the_rfc() -> None:
    body = webpush.encrypt(PLAIN, UA_PUBLIC, AUTH, salt=raw(SALT), server_private=raw(AS_PRIVATE))
    assert body == raw(BODY)


def test_round_trip_with_fresh_keys() -> None:
    key, p256dh, auth = browser()
    first = webpush.encrypt(b"hello", p256dh, auth)
    assert decrypt(first, key, auth) == b"hello"
    assert webpush.encrypt(b"hello", p256dh, auth) != first


def test_the_size_limit() -> None:
    _, p256dh, auth = browser()
    webpush.encrypt(b"x" * 3000, p256dh, auth)
    with pytest.raises(ValueError):
        webpush.encrypt(b"x" * 3001, p256dh, auth)


def test_check_keys() -> None:
    _, p256dh, auth = browser()
    webpush.check_keys(p256dh, auth)
    webpush.check_keys(p256dh + "=", auth)
    off_curve = b64(b"\x04" + b"\x01" * 64)
    for bad in ((off_curve, auth), (p256dh, b64(bytes(15))), ("!!", auth), (p256dh, None)):
        with pytest.raises(ValueError):
            webpush.check_keys(*bad)


def test_the_vapid_token() -> None:
    private, public = webpush.generate_key()
    header = webpush.vapid_auth(
        "https://Push.example.com/a/b", private, public, "mailto:a@example.com", 1000.0
    )
    token, key = header.removeprefix("vapid t=").split(", k=")
    head, claims, signature = token.split(".")
    assert key == public and json.loads(raw(head)) == {"typ": "JWT", "alg": "ES256"}
    assert json.loads(raw(claims)) == {
        "aud": "https://push.example.com",
        "exp": 1000 + 12 * 3600,
        "sub": "mailto:a@example.com",
    }
    r, s = raw(signature)[:32], raw(signature)[32:]
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw(public)).verify(
        encode_dss_signature(int.from_bytes(r, "big"), int.from_bytes(s, "big")),
        f"{head}.{claims}".encode(),
        ec.ECDSA(hashes.SHA256()),
    )


@pytest.mark.parametrize(
    ("configured", "public", "expected"),
    [
        ("mailto:me@example.com", "https://box1.example.com", "mailto:me@example.com"),
        ("", "https://box1.example.com", "https://box1.example.com"),
        (None, "http://box1.example.com", "mailto:push@example.com"),
        (None, "", "mailto:push@example.com"),
    ],
)
def test_the_subject(configured, public, expected) -> None:
    assert webpush.subject_of(configured, public) == expected


def test_without_the_library(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(sys.modules):
        if name.split(".")[0] == "cryptography":
            monkeypatch.setitem(sys.modules, name, None)
    assert webpush.available() is False


def store_with_browser(tmp_path: Path) -> tuple[PushStore, object, str]:
    store = PushStore(Paths.from_env({"ACTL_HOME": str(tmp_path)}), clock=FakeClock())
    key, p256dh, auth = browser()
    store.subscribe("d1", {"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}}, "ua")
    return store, key, auth


def sending(store, item=None, status: int | None = 201, topic="a-0011"):
    seen: list = []

    def post(url, body, headers):
        seen.append((url, body, headers))
        return status

    found = webpush.push(
        store, "d1", item or note(), ttl=60, urgency="high", topic=topic, post=post
    )
    return found, seen


def test_a_push(tmp_path: Path) -> None:
    store, key, auth = store_with_browser(tmp_path)
    status, ((url, body, headers),) = sending(store, topic="a/b " + "c" * 40)
    assert status == 201 and url == ENDPOINT
    assert headers["TTL"] == "60" and headers["Urgency"] == "high"
    assert headers["Topic"] == "ab" + "c" * 30
    assert headers["Content-Encoding"] == "aes128gcm"
    assert headers["Content-Type"] == "application/octet-stream"
    assert headers["Authorization"].startswith("vapid t=")
    sent = json.loads(decrypt(body, key, auth))
    assert sent == {
        "v": 1,
        "id": "n-1",
        "kind": "question",
        "title": "alice-api asked a question",
        "text": "web/api",
        "url": "/app/agents/box1/c-1",
        "tag": "a-0011223344556677",
        "since": "2030-01-01T00:00:00+00:00",
        "count": 1,
        "actions": ["open", "reply"],
    }
    assert store.subscription("d1")["ok_at"]


def test_agent_text_only_when_the_device_asks(tmp_path: Path) -> None:
    store, key, auth = store_with_browser(tmp_path)
    store.save_settings("d1", {"show_text": True})
    _, ((_, body, _),) = sending(store)
    assert json.loads(decrypt(body, key, auth))["detail"] == "which port?"


def test_outcomes_are_booked(tmp_path: Path) -> None:
    store, _, _ = store_with_browser(tmp_path)
    assert sending(store, status=None)[0] is None
    assert store.subscription("d1")["fails"]["soft"] == 1

    def broken(url, body, headers):
        raise OSError("no route")

    assert webpush.push(store, "d1", note(), ttl=1, urgency="low", topic="", post=broken) is None
    assert store.subscription("d1")["fails"]["soft"] == 2
    assert sending(store, status=410)[0] == 410 and store.subscription("d1") is None
    assert sending(store) == (None, [])


def test_the_default_post_follows_the_switch(tmp_path: Path, monkeypatch) -> None:
    store, _, _ = store_with_browser(tmp_path)
    seen: list = []
    monkeypatch.setattr(send, "post", lambda *a, **kw: seen.append(kw) or 201)
    monkeypatch.delenv(send.LOOPBACK_ENV, raising=False)
    webpush.push(store, "d1", note(), ttl=1, urgency="low", topic="")
    monkeypatch.setenv(send.LOOPBACK_ENV, "1")
    webpush.push(store, "d1", note(id="n-2"), ttl=1, urgency="low", topic="")
    assert seen == [{"allow_loopback": False}, {"allow_loopback": True}]


def test_the_contributor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(webpush, "subject", webpush.PLACEHOLDER_SUBJECT)
    monkeypatch.setattr(send, "allowed_hosts", ())
    config = Config({"notify": {"subject": "mailto:a@example.com", "push_hosts": ["example.com"]}})
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    found = boot(builtin.contributors(config=config, env={}), paths=paths, config=config)
    kinds_found = {k.id for k in found.points.items("core.notify_kinds")}
    assert {"permission", "question", "error", "done", "handoff", "limited", "device", "test"} <= (
        kinds_found
    )
    channel = next(c for c in found.points.items("core.notify_channels") if c.id == "webpush")
    assert channel.per_device
    command = next(c for c in found.points.items("core.cli") if c.name == "notify")
    assert command.target == "agentctl_core.cli.notify:Command"
    assert webpush.subject == "mailto:a@example.com" and send.allowed_hosts == ("example.com",)
    calls: list = []
    monkeypatch.setattr(webpush, "push", lambda *a, **kw: calls.append((a[1], kw)))
    channel.send(note(kind="handoff"), {"device": "d1", "role": "owner", "settings": {}})
    assert calls == [("d1", {"ttl": 7200, "urgency": "low", "topic": "a-0011223344556677"})]
    found.bus.close()


@pytest.mark.parametrize("on", [False, True])
def test_the_server_warns_of_the_loopback_switch(tmp_path, monkeypatch, caplog, on) -> None:
    monkeypatch.setattr(webpush, "subject", webpush.PLACEHOLDER_SUBJECT)
    if on:
        monkeypatch.setenv(send.LOOPBACK_ENV, "1")
    else:
        monkeypatch.delenv(send.LOOPBACK_ENV, raising=False)
    config = Config()
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    found = boot(builtin.contributors(config=config, env={}), paths=paths, config=config)
    workers = {w.id: w for w in found.points.items("core.workers")}
    assert ("notify-loopback" in workers) is on
    if on:
        workers["notify-loopback"].run(None)
        assert send.LOOPBACK_ENV in caplog.text
    found.bus.close()
