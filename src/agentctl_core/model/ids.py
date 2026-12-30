"""Names of things: harness kinds, agent keys, host names, refs and short ids."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import socket
from collections.abc import Mapping

from agentctl_core.kernel.config import Config, load
from agentctl_core.kernel.errors import ConfigError
from agentctl_core.kernel.paths import KEY_RE, Paths

_KIND_RE = re.compile(r"[a-z][a-z0-9_]{0,15}")
_HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_HOST_BAD = re.compile(r"[^a-z0-9_.-]")


def valid_kind(kind: str) -> bool:
    return _KIND_RE.fullmatch(kind) is not None


def valid_key(key: str) -> bool:
    # ".." is refused on its own: keys become file names.
    return KEY_RE.fullmatch(key) is not None and ".." not in key


def valid_host(name: str) -> bool:
    return _HOST_RE.fullmatch(name) is not None


def new_key(kind: str) -> str:
    if not valid_kind(kind):
        raise ValueError(f"invalid harness kind: {kind!r}")
    return f"{kind}-{secrets.token_hex(6)}"


def sid(host: str, key: str) -> str:
    """Six hex digits for people to read and type; not a security boundary."""
    return hashlib.sha1((host + key).encode(), usedforsecurity=False).hexdigest()[:6]


def ref(host: str, key: str) -> str:
    return f"{host}/{key}"


def parse_ref(text: str) -> tuple[str | None, str]:
    host, slash, key = text.partition("/")
    return (host, key) if slash else (None, text)


def own_host(config: Config | None = None, env: Mapping[str, str] | None = None) -> str:
    """ACTL_HOST_NAME, else [instance] host_name, else the short system host name."""
    env = os.environ if env is None else env
    name = env.get("ACTL_HOST_NAME")
    if name:
        return _chosen(name, "ACTL_HOST_NAME")
    if config is None:
        config = load(Paths.from_env(env))
    name = config.get("instance.host_name", "")
    if name:
        return _chosen(name, "instance.host_name")
    return _sanitise(socket.gethostname().split(".", 1)[0])


def _chosen(name: str, source: str) -> str:
    if not valid_host(name):
        raise ConfigError(source, None, f"invalid host name: {name!r}")
    return name


def _sanitise(name: str) -> str:
    if valid_host(name):
        return name
    cleaned = _HOST_BAD.sub("-", name.lower())
    return cleaned.lstrip("_.-")[:64] or "host"
