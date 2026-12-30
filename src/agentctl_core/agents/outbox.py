"""Files an agent published for a person: <cwd>/.actl/outbox/, flat, regular files only."""

from __future__ import annotations

import os
import stat
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from agentctl_core.agents import gitx, rails, records
from agentctl_core.agents.uploads import journal, make_dirs, plain_dir, sanitize_name, store
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.paths import expand_user
from agentctl_core.model.types import Actor, Agent, OutboxFile

MAX_FILE, MAX_LIST, CHUNK = 100_000_000, 50, 65536


def _root(rec: Agent) -> Path | None:
    if not (rec.cwd and os.path.isabs(rec.cwd)):
        return None
    root = Path(rec.cwd) / ".actl" / "outbox"
    return root if plain_dir(root.parent) and plain_dir(root) else None


def _valid(name: str) -> bool:
    """One plain, visible path component."""
    return (
        bool(name)
        and not name.startswith(".")
        and "/" not in name
        and "\\" not in name
        and name.isprintable()
        and len(name.encode("utf-8", "replace")) <= 255
    )


def outbox_list(ref: str | Agent) -> tuple[OutboxFile, ...]:
    root = _root(records.fetch(ref))
    found = []
    for entry in os.scandir(root) if root else ():
        info = entry.stat(follow_symlinks=False)
        if _valid(entry.name) and stat.S_ISREG(info.st_mode) and info.st_size <= MAX_FILE:
            found.append(OutboxFile(entry.name, info.st_size, info.st_mtime))
    return tuple(sorted(found, key=lambda f: (-f.mtime, f.name))[:MAX_LIST])


def _open(path: Path) -> tuple[int, int]:
    """(descriptor, size) of a regular file of at most MAX_FILE bytes, not through a link."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
        os.close(fd)
        raise OSError("not a regular file of an allowed size")
    return fd, info.st_size


def _read(handle: Any, size: int) -> Iterator[bytes]:
    with handle:
        while size > 0 and (chunk := handle.read(min(CHUNK, size))):
            size -= len(chunk)
            yield chunk


def outbox_open(ref: str | Agent, name: str) -> tuple[Iterator[bytes], int]:
    root = _root(records.fetch(ref))
    try:
        if root is None or not _valid(name):
            raise OSError
        fd, size = _open(root / name)
    except OSError:
        raise NotFound("no such file") from None
    return _read(os.fdopen(fd, "rb"), size), size


def outbox_publish(path: str, *, actor: Actor, move: bool = False) -> dict[str, Any]:
    """Copy (or move) a file into the outbox of the agent `actor.agent` names: the agent itself,
    or the one a person chose. A relative path starts at that agent's directory."""
    if not actor.agent:
        raise Refused("bad_request", "name the agent whose outbox this is")
    rec = records.fetch(actor.agent)
    rails.check(actor, "outbox_publish", rec)
    if not (rec.cwd and os.path.isabs(rec.cwd) and os.path.isdir(rec.cwd)):
        raise Refused("bad_request", "this agent has no working directory")
    cwd = Path(os.path.realpath(rec.cwd))
    source = Path(os.path.realpath(cwd / expand_user(path)))
    allowed = (cwd, Path(os.path.realpath(tempfile.gettempdir())))
    if source.is_relative_to(cwd / ".actl" / "outbox"):
        raise Refused("bad_request", "that file is already in the outbox")
    if not any(source.is_relative_to(place) for place in allowed):
        where = " or ".join(map(str, allowed))
        raise Refused("bad_request", f"only files inside {where} can be published")
    try:
        fd, _ = _open(source)
    except OSError:
        raise Refused("bad_request", f"not a readable file of at most 100 MB: {path}") from None
    with os.fdopen(fd, "rb") as handle:
        root = make_dirs(cwd, ".actl", "outbox")
        if len(outbox_list(rec)) >= MAX_LIST:
            raise Refused("bad_request", f"the outbox holds {MAX_LIST} files; remove some first")
        gitx.exclude(cwd)
        chunks = iter(lambda: handle.read(CHUNK), b"")
        name, size = store(root, sanitize_name(source.name), chunks, MAX_FILE)
    if move:
        source.unlink(missing_ok=True)
    journal(rec, "agent.published", {"name": name, "bytes": size}, actor)
    return {"name": name, "bytes": size, "rel": f".actl/outbox/{name}"}
