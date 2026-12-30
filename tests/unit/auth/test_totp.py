import base64
from urllib.parse import parse_qs, urlsplit

import pytest

from agentctl_core.auth import totp
from agentctl_core.auth.types import PAIR_ALPHABET

# The SHA1 secret of the RFC 6238 test vectors.
SECRET = base64.b32encode(b"12345678901234567890").decode()


@pytest.mark.parametrize(
    ("time", "code"),
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_the_rfc_vectors(time: int, code: str) -> None:
    assert totp.at(SECRET, time // 30) == code


def test_a_new_secret_is_160_bits_of_base32_without_padding() -> None:
    secret = totp.new_secret()
    assert len(secret) == 32 and "=" not in secret
    assert len(base64.b32decode(secret)) == 20
    assert secret != totp.new_secret()


def test_the_link_names_the_account_and_the_parameters() -> None:
    link = urlsplit(totp.uri("ABCD", "owner@box1.example.com"))
    assert (link.scheme, link.netloc) == ("otpauth", "totp")
    assert link.path == "/agentctl-core:owner@box1.example.com"
    assert parse_qs(link.query) == {
        "secret": ["ABCD"],
        "issuer": ["agentctl-core"],
        "algorithm": ["SHA1"],
        "digits": ["6"],
        "period": ["30"],
    }
    assert "?x" not in totp.uri("ABCD", "a?x").split("?")[0]


NOW = 1_900_000_015.0
STEP = int(NOW // 30)


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_one_step_either_side_is_accepted(offset: int) -> None:
    assert totp.match(SECRET, totp.at(SECRET, STEP + offset), NOW, -1) == STEP + offset


@pytest.mark.parametrize("offset", [-2, 2])
def test_two_steps_away_is_not(offset: int) -> None:
    assert totp.match(SECRET, totp.at(SECRET, STEP + offset), NOW, -1) is None


def test_a_used_step_and_older_ones_are_refused() -> None:
    assert totp.match(SECRET, totp.at(SECRET, STEP), NOW, STEP) is None
    assert totp.match(SECRET, totp.at(SECRET, STEP - 1), NOW, STEP) is None
    assert totp.match(SECRET, totp.at(SECRET, STEP + 1), NOW, STEP) == STEP + 1


@pytest.mark.parametrize(
    "code", ["", "12345", "1234567", " 123456", "123456\n", "12345a", None, 123456]
)
def test_only_six_ascii_digits(code: object) -> None:
    assert totp.match(SECRET, code, NOW, -1) is None


def test_other_digits_of_the_same_value_are_refused() -> None:
    wide = totp.at(SECRET, STEP).translate({ord(str(d)): 0xFF10 + d for d in range(10)})
    assert totp.match(SECRET, wide, NOW, -1) is None


def test_recovery_codes() -> None:
    codes = totp.recovery_codes()
    assert len(set(codes)) == 10
    for code in codes:
        head, _, tail = code.partition("-")
        assert len(head) == len(tail) == 5 and set(head + tail) <= set(PAIR_ALPHABET)


def test_recovery_codes_hash_like_pairing_codes_are_read() -> None:
    assert totp.recovery_hash("abcde-fghjk") == totp.recovery_hash(" ABCDE FGHJK ")
    assert totp.recovery_hash("ABCDE-FGHJK") != totp.recovery_hash("ABCDE-FGHJL")
    assert len(totp.recovery_hash("ABCDE-FGHJK")) == 64
