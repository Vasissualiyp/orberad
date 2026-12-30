"""Nothing about a person or a machine is in the repository.

Home directories are those of the example users, addresses are loopback or documentation ones,
and the host and user name of the machine running the test appear nowhere.
"""

from __future__ import annotations

import getpass
import ipaddress
import re
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff2", ".lock"}
SKIP_NAMES = {"package-lock.json"}
EXAMPLE_USERS = {"alice", "bob"}
# Names that say nothing about a machine or a person, and are ordinary words.
GENERIC_NAMES = frozenset(
    {
        "admin",
        "alice",
        "bob",
        "box",
        "build",
        "builder",
        "ci",
        "debian",
        "dev",
        "docker",
        "fedora",
        "linux",
        "localhost",
        "mac",
        "nixbld",
        "nixos",
        "nobody",
        "root",
        "runner",
        "test",
        "ubuntu",
        "user",
        "vm",
        "work",
    }
)
NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "0.0.0.0/32",
        "255.255.255.255/32",
        "192.0.2.0/24",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "::1/128",
        "::/128",
        "2001:db8::/32",
    )
)
HOME = re.compile(r"(?<![\w.-])/(?:home|Users)/([A-Za-z0-9_][A-Za-z0-9_.-]*)")
IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w]|\.\d)")
# A first group of 3 or 4 digits leaves slices such as x[1::2] and clock times alone.
IPV6 = re.compile(
    r"(?<![\w:.])[0-9A-Fa-f]{3,4}:(?:[0-9A-Fa-f]{0,4}:){1,6}[0-9A-Fa-f]{0,4}(?![\w:])"
)


def tracked_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [ROOT / line for line in out.splitlines() if line]


def machine_names() -> set[str]:
    try:
        user = getpass.getuser()
    except (OSError, KeyError):
        user = ""
    names = {user, socket.gethostname().partition(".")[0]}
    return {n.lower() for n in names if len(n) > 2 and n.lower() not in GENERIC_NAMES}


def foreign_address(text: str) -> bool:
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return not any(address in network for network in NETWORKS)


def findings(text: str, names: set[str]) -> list[str]:
    found = [
        f"home of {m[1]}" for m in HOME.finditer(text) if m[1].rstrip(".") not in EXAMPLE_USERS
    ]
    for pattern in (IPV4, IPV6):
        found += [f"address {m[0]}" for m in pattern.finditer(text) if foreign_address(m[0])]
    for name in names:
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text, re.IGNORECASE):
            found.append("this machine's host or user name")
    return found


def test_nothing_personal_is_in_the_repository() -> None:
    names = machine_names()
    hits = []
    for path in tracked_files():
        if path.suffix in SKIP_SUFFIXES or path.name in SKIP_NAMES or not path.is_file():
            continue
        text = f"{path.relative_to(ROOT)}\n{path.read_text(encoding='utf-8', errors='replace')}"
        hits += [f"{path.relative_to(ROOT)}: {hit}" for hit in findings(text, names)]
    assert hits == []


# The samples are put together here so that this file passes its own check.
@pytest.mark.parametrize(
    ("text", "refused"),
    [
        ("/home/" + "alice/src and /Users/" + "bob", False),
        ("in /home/" + "carol/src", True),
        ("open /Users/" + "carol", True),
        ("see https://example.com/home/" + "page", False),
        ("127.0.0.1:8790 and 192.0.2.7 and 0.0.0.0", False),
        ("10.1.2." + "3", True),
        ("at 100.64.0." + "1.", True),
        ("::1 and 2001:db8::5 at 12:00:00, x[1::2]", False),
        ("fd12:34" + "56::1", True),
        ("on Quux-Host, today", True),
        ("quux-hosting", False),
    ],
)
def test_the_checker(text: str, refused: bool) -> None:
    assert bool(findings(text, {"quux-host"})) is refused
