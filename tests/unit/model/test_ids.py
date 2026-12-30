from __future__ import annotations

import hashlib
import socket

import pytest

from agentctl_core.kernel.config import load
from agentctl_core.kernel.errors import ConfigError
from agentctl_core.kernel.paths import Paths
from agentctl_core.model import ids


@pytest.mark.parametrize(
    ("kind", "ok"),
    [
        ("claude", True),
        ("a_1", True),
        ("a" * 16, True),
        ("a" * 17, False),
        ("Claude", False),
        ("1a", False),
        ("a-b", False),
        ("", False),
        ("fake\n", False),
    ],
)
def test_kind_rule(kind: str, ok: bool) -> None:
    assert ids.valid_kind(kind) is ok


@pytest.mark.parametrize(
    ("key", "ok"),
    [
        ("claude-0a1b2c3d4e5f", True),
        ("claude-a.b_c-d", True),
        ("claude-" + "a" * 64, True),
        ("claude-" + "a" * 65, False),
        ("claude-a..b", False),
        ("claude-..", False),
        ("claude-../x", False),
        ("claude-a/b", False),
        ("claude-", False),
        ("claude", False),
        ("claude-a\n", False),
    ],
)
def test_key_rule(key: str, ok: bool) -> None:
    assert ids.valid_key(key) is ok


@pytest.mark.parametrize(
    ("name", "ok"),
    [
        ("box1", True),
        ("Box-1.lan_x", True),
        ("a" * 64, True),
        ("a" * 65, False),
        ("-box", False),
        ("a/b", False),
        ("", False),
    ],
)
def test_host_rule(name: str, ok: bool) -> None:
    assert ids.valid_host(name) is ok


def test_new_keys_are_well_formed_and_differ() -> None:
    keys = {ids.new_key("fake") for _ in range(100)}
    assert len(keys) == 100
    for key in keys:
        kind, suffix = key.split("-")
        assert kind == "fake" and len(suffix) == 12 and int(suffix, 16) >= 0
        assert suffix == suffix.lower()
        assert ids.valid_key(key)
    with pytest.raises(ValueError, match="kind"):
        ids.new_key("../x")


def test_sid_and_refs() -> None:
    expected = hashlib.sha1(b"box1claude-abc").hexdigest()[:6]
    assert ids.sid("box1", "claude-abc") == expected
    assert ids.ref("box1", "claude-x") == "box1/claude-x"
    assert ids.parse_ref("box1/claude-x") == ("box1", "claude-x")
    assert ids.parse_ref("claude-x") == (None, "claude-x")


def config_with(text: str):
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(text)
    return load(paths)


def test_own_host_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "gethostname", lambda: "system.example.com")
    config = config_with('[instance]\nhost_name = "configured"\n')
    assert ids.own_host(config, {"ACTL_HOST_NAME": "fromenv"}) == "fromenv"
    assert ids.own_host(config, {}) == "configured"
    assert ids.own_host(config_with(""), {}) == "system"


def test_own_host_reads_the_config_when_none_is_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_with('[instance]\nhost_name = "configured"\n')
    monkeypatch.delenv("ACTL_HOST_NAME")
    assert ids.own_host() == "configured"


def test_own_host_refuses_bad_chosen_names() -> None:
    with pytest.raises(ConfigError):
        ids.own_host(config_with(""), {"ACTL_HOST_NAME": "a/b"})
    with pytest.raises(ConfigError):
        ids.own_host(config_with('[instance]\nhost_name = "a b"\n'), {})


@pytest.mark.parametrize(
    ("system", "name"),
    [
        ("My Laptop", "my-laptop"),
        ("_Box!", "box-"),
        ("", "host"),
        ("___", "host"),
        ("x" * 80 + ".lan", "x" * 64),
        ("Good-Name", "Good-Name"),
    ],
)
def test_system_name_is_sanitised(monkeypatch: pytest.MonkeyPatch, system: str, name: str) -> None:
    monkeypatch.setattr(socket, "gethostname", lambda: system)
    assert ids.own_host(config_with(""), {}) == name
