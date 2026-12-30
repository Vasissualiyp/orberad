import logging
import time

import pytest

from orberad.kernel import log, redact

A = "a1B2c3D4e5"


@pytest.mark.parametrize(
    ("kind", "secret"),
    [
        ("anthropic", "sk-ant-" + A * 3),
        ("openai", "sk-" + A * 3),
        ("openai", "sk-proj-" + A * 3),
        ("github", "ghp_" + A * 4),
        ("github", "github_pat_" + A * 5),
        ("aws", "AKIA" + "ABCD1234" * 2),
        ("slack", "xoxb-" + A * 2),
        ("telegram", "123456789:" + "a" * 35),
        ("telegram", "123456789:" + "a" * 34 + "-"),
        ("jwt", "eyJ" + A * 2 + "." + A * 2 + "." + A * 2),
        ("gitlab", "glpat-" + A * 2),
        ("gitlab", "glpat-" + A * 3 + ".01.abc123"),
        ("google", "AIza" + A * 3 + "-_abc"),
        ("npm", "npm_" + A * 3 + "abcdef"),
    ],
)
def test_token_shapes(kind, secret):
    assert redact.text(f"prefix {secret} suffix") == f"prefix ‹redacted:{kind}› suffix"


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("password=hunter2", "password=‹redacted:secret›"),
        ("PASSWD: hunter2", "PASSWD: ‹redacted:secret›"),
        ("export API_KEY=abc123", "export API_KEY=‹redacted:secret›"),
        ("apikey = 'a b c'", "apikey = '‹redacted:secret›'"),
        ("GITHUB_TOKEN=abc123", "GITHUB_TOKEN=‹redacted:secret›"),
        ("AWS_SECRET_ACCESS_KEY=abc123", "AWS_SECRET_ACCESS_KEY=‹redacted:secret›"),
        ('{"token": "abc123", "u": 1}', '{"token": "‹redacted:secret›", "u": 1}'),
        ("Authorization: Bearer abc.def", "Authorization: Bearer ‹redacted:bearer›"),
        ("proxy-authorization: Basic YWxpY2U6eA==", "proxy-authorization: Basic ‹redacted:basic›"),
        ('{"authorization": "bearer abc"}', '{"authorization": "bearer ‹redacted:bearer›"}'),
        (
            "git clone https://bob:pa55@example.com/x.git",
            "git clone https://‹redacted:url_credentials›@example.com/x.git",
        ),
        (
            "fetch HTTPS://tok3n@example.com/x.git",
            "fetch HTTPS://‹redacted:url_credentials›@example.com/x.git",
        ),
    ],
)
def test_values_only_are_replaced(given, expected):
    assert redact.text(given) == expected
    assert redact.text(expected) == expected


def marker(edge, label=""):
    """A PEM marker line, put together here so that no file holds one."""
    return f"-----{edge} {label}PRIVATE" + " KEY-----"


def test_private_keys_whole_or_cut():
    block = f"{marker('BEGIN', 'OPENSSH ')}\nAAAA\n{marker('END', 'OPENSSH ')}"
    assert redact.text(f"a\n{block}\nb") == "a\n‹redacted:private_key›\nb"
    cut = f"a\n{marker('BEGIN', 'RSA ')}\nMIIE\nmore"
    assert redact.text(cut) == "a\n‹redacted:private_key›"


@pytest.mark.parametrize(
    "harmless",
    [
        "0123456789abcdef0123456789abcdef01234567",
        "sha256:" + "ab12cd34" * 8,
        "3fa257fb-3bc5-49f5-a283-6f0fa628739a",
        "the secret to good code is tests",
        "a token",
        "token=",
        "max_tokens=4096",
        "tokens: 1234",
        "token_count: 5",
        "password: $PASSWORD",
        "API_KEY=${API_KEY}",
        "password = None",
        "task-description-with-a-long-hyphenated-name",
        "https://example.com/path?x=1",
        "git@example.com:alice/repo.git",
        "ssh://git@example.com/repo",
        "1234567:short",
        "AKIAshort",
        "",
    ],
)
def test_harmless_text_is_left_alone(harmless):
    assert redact.text(harmless) == harmless


JWT = "eyJ" + A * 2 + "." + A * 2 + "." + A * 2


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (f"session-{JWT};", "session-‹redacted:jwt›;"),
        (f"long-enough-name.{JWT}", "long-enough-name.‹redacted:jwt›"),
        (f"eyJshort.{JWT}", "eyJshort.‹redacted:jwt›"),
        (f"{JWT} {JWT}", "‹redacted:jwt› ‹redacted:jwt›"),
        (f"x{JWT}", f"x{JWT}"),
    ],
)
def test_where_a_jwt_begins(given, expected):
    assert redact.text(given) == expected


HOSTILE = [
    "eyJ", "-eyJ", "-eyJa.", "-eyJ" + "a" * 12 + ".", "a", "a-", "A", " ", "'", '"',
    "sk-", "sk-ant-", "ghp_", "github_pat_", "AKIA", "xoxb-", "glpat-", "glpat-" + A * 2 + ".",
    "AIza", "npm_", "1234567890:", "1234567890:" + "a" * 34, "://", "://a:", "://a:b", ":", "=",
    "token", "token_", "token_a_a_a_a", "token ", "token=", 'token="', "token=' ", 'token=" \'',
    "authorization", "authorization:", "authorization: basic ", "authorization ",
    "-----BEGIN ", "-----BEGIN PRIVATE", "PRIVATE KEY", "-----END ", marker("BEGIN"),
]  # fmt: skip


@pytest.mark.parametrize("piece", HOSTILE)
@pytest.mark.parametrize("head", ["", "token", "authorization: basic", "-----BEGIN ", "eyJ"])
def test_hostile_text_takes_linear_time(head, piece):
    given = head + piece * (100_000 // len(piece)) + " x"

    def timed():
        started = time.process_time()
        redact.text(given)
        return time.process_time() - started

    assert any(timed() < 0.2 for _ in range(3))


def test_value_recurses():
    given = {"a": ["password=x1", ("password=x2", 3)], "password=k": None}
    hidden = "password=‹redacted:secret›"
    assert redact.value(given) == {"a": [hidden, (hidden, 3)], "password=k": None}


def test_none():
    assert redact.text(None) == ""


def test_extra_patterns(tmp_path, monkeypatch, caplog):
    extra = tmp_path / "extra"
    extra.write_text("# comment\n\nzz-\\d+\n([\n")
    monkeypatch.setenv("ORBERAD_REDACT_EXTRA", str(extra))
    assert redact.text("id zz-123") == "id ‹redacted:extra›"
    assert "line 4" in caplog.text
    extra.write_text("yy-\\d+\n")
    import os

    os.utime(extra, ns=(1, 1))
    assert redact.text("zz-1 yy-2") == "zz-1 ‹redacted:extra›"
    monkeypatch.setenv("ORBERAD_REDACT_EXTRA", str(tmp_path / "missing"))
    assert redact.text("yy-2") == "yy-2"


@pytest.mark.parametrize(
    ("path", "hidden"),
    [
        (".env", True),
        ("/srv/app/.env.local", True),
        ("certs/server.PEM", True),
        ("tls.key", True),
        ("id_ed25519", True),
        ("my-secrets.yaml", True),
        ("aws-credentials", True),
        ("x.age", True),
        ("nix/secrets.nix", True),
        ("~/.ssh/config", True),
        ("/home/alice/.ssh/known_hosts", True),
        ("~/.config/sops/age/keys.txt", True),
        ("'~/.ssh/config'", True),
        ("src/main.py", False),
        ("~/.config/git/config", False),
        ("environment.md", False),
        ("", False),
        (".", False),
    ],
)
def test_path_hidden(path, hidden):
    assert redact.path_hidden(path) is hidden


def test_log_messages_are_redacted(caplog, monkeypatch):
    monkeypatch.setenv("ORBERAD_LOG", "debug")
    logger = log.get("test")
    assert logger.name == "orberad.test" and log.get("orberad.test") is logger
    assert logger.isEnabledFor(logging.DEBUG)
    logger.info("got %s", "password=hunter2")
    logger.info("bad %d", "password=hunter3")
    try:
        raise ValueError("password=hunter4")
    except ValueError:
        logger.exception("failed", stack_info=True)
    assert "hunter" not in caplog.text and caplog.text.count("‹redacted:secret›") >= 3
    logging.getLogger("orberad").setLevel(logging.NOTSET)
    monkeypatch.delenv("ORBERAD_LOG")
    assert not log.get("test").isEnabledFor(logging.INFO)
