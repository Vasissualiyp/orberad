"""Login: device sessions, pairing, owner matching, CSRF, rate limits and the audit log."""

from __future__ import annotations

import hashlib
import ipaddress
import os
import stat
from pathlib import Path

ROLES = ("owner", "viewer")
NAME_MAX = 40
CHANNEL = "channel:"  # the method of a linked chat is this and the channel's id


def private_dir(directory: Path) -> Path:
    """Create the directory of the login files, readable by this user alone."""
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)  # the state directory
    directory.mkdir(mode=0o700, exist_ok=True)
    if stat.S_IMODE(os.stat(directory).st_mode) != 0o700:
        os.chmod(directory, 0o700)
    return directory


def digest(secret: str) -> str:
    """SHA-256 hex of a token or code; accepts any string a client can send."""
    return hashlib.sha256(secret.encode("utf-8", "surrogatepass")).hexdigest()


def client_key(address: str) -> str:
    """The rate and delay key of a client: an IPv6 address becomes its /64, an IPv4-mapped one its
    IPv4 address; anything else (IPv4, "unix") is unchanged."""
    try:
        found = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return address
    if not isinstance(found, ipaddress.IPv6Address):
        return address
    if found.ipv4_mapped is not None:
        return str(found.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(found) >> 64 << 64, 64)))


def clean_name(name: str | None, limit: int = NAME_MAX) -> str:
    """A device name as one short line of printable characters."""
    printable = "".join(c if c.isprintable() else " " for c in str(name or "")[:1000])
    return " ".join(printable.split())[:limit].strip()
