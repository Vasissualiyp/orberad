"""The plugins' Python packages as boot sees them: which directory, whether it serves a plugin.

Standard library only: it runs at boot. Version ranges are not evaluated here; `pydeps` does that
when it installs.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import sysconfig
from collections.abc import Sequence
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING

from agentctl_core.kernel.paths import Paths

if TYPE_CHECKING:
    from agentctl_core.plugins.manifest import Manifest

COMPLETE = ".complete"
_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_NOT_INSTALLED = "Python packages are not installed; run actl plugin sync"
_OTHER_PYTHON = "Python packages were installed for another Python; run actl plugin sync"


def key(requirements: Sequence[str]) -> str:
    """The name of the packages directory: other requirements or another Python, another one."""
    what = {
        "req": sorted(requirements),
        "py": f"{sys.version_info[0]}.{sys.version_info[1]}",
        "plat": sysconfig.get_platform(),
        "impl": sys.implementation.name,
    }
    return hashlib.sha256(json.dumps(what, sort_keys=True).encode()).hexdigest()[:16]


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def base_path(paths: Paths) -> list[str]:
    """sys.path without what plugins added: a plugin must not pass for actl's own environment."""
    out = []
    for entry in sys.path:
        path = Path(entry)
        if not path.is_absolute() or path.is_relative_to(paths.plugins_dir):
            continue
        if not (path.parent / "plugin.toml").is_file():  # the src/ of a linked or config tree
            out.append(entry)
    return out


def installed(path: list[str]) -> dict[str, metadata.Distribution]:
    """The distributions found on `path`, by normalised name; the first one wins, as on import."""
    out: dict[str, metadata.Distribution] = {}
    for found in metadata.distributions(path=path):
        name = found.metadata["Name"] if found.metadata else None
        if name:
            out.setdefault(normalise(name), found)
    return out


def complete(directory: Path, wanted: str) -> bool:
    """Whether the installation into `directory` finished, for this key."""
    try:
        return (directory / COMPLETE).read_text(encoding="ascii").strip() == wanted
    except (OSError, UnicodeDecodeError):
        return False


def _current(python: dict) -> bool:
    """Whether the lock's packages were chosen for this Python and, if in a directory, are there."""
    if key(python.get("requirements", [])) != python.get("key"):
        return False
    directory = python.get("dir")
    return directory is None or (
        os.path.isabs(directory) and complete(Path(directory), python["key"])
    )


def check(paths: Paths, lock: dict, m: Manifest) -> tuple[str, str]:
    """("ok" | "blocked" | "needs-sync", why) for the packages `m` declares."""
    if not m.python:
        return "ok", ""
    python = lock.get("python") or {}
    if sorted(python.get("by_plugin", {}).get(m.id, [])) != sorted(m.python):
        return "needs-sync", _NOT_INSTALLED
    if not _current(python):
        return "needs-sync", _OTHER_PYTHON
    directory = python.get("dir")
    found = installed(base_path(paths) + ([directory] if directory else []))
    for requirement in m.python:
        # A marker may exclude this platform and cannot be judged without `packaging`.
        name = _NAME.match(requirement)
        if ";" not in requirement and name and normalise(name[1]) not in found:
            return "blocked", f"Python package {name[1]} is missing"
    return "ok", ""


def activate(lock: dict) -> None:
    """Append the packages directory to the END of sys.path, so that actl's own packages win."""
    python = lock.get("python") or {}
    directory = python.get("dir")
    if directory and directory not in sys.path and _current(python):
        sys.path.append(directory)
