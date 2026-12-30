"""Files a person sends to an agent: <cwd>/.actl/uploads/<batch>/, or under the state directory
when the agent's directory is gone. Nothing is overwritten and no link is followed."""

from __future__ import annotations

import mimetypes
import os
import re
import secrets
import shutil
import stat
import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentctl_core.agents import gitx, rails, records
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import bad_request as _bad
from agentctl_core.kernel.text import safe_name
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent, Event, Upload

MAX_FILE, MAX_MESSAGE, QUOTA, KEEP_DAYS = 100_000_000, 300_000_000, 1_000_000_000, 14
MAX_ATTACHMENTS = 20
BATCH = r"\d{8}-\d{6}-[0-9a-f]{6}"
REL = re.compile(rf"\.actl/uploads/{BATCH}/[^/\\\x00-\x1f]{{1,108}}")


def sanitize_name(name: str, default: str = "file") -> str:
    out = safe_name(name)
    return default if out == "file" and name != "file" else out


def plain_dir(path: Path) -> bool:
    """A real directory, not a link to one."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def make_dirs(base: Path, *parts: str) -> Path:
    """`base`/parts, each part created if missing and refused unless a plain directory."""
    for part in parts:
        base = base / part
        if not os.path.lexists(base):
            base.mkdir(mode=0o700, exist_ok=True)
        if not plain_dir(base):
            raise _bad(f"{base} is not a plain directory")
    return base


def store(folder: Path, name: str, chunks: Iterable[bytes], limit: int, length: int | None = None):
    """Write a new file of at most `limit` bytes into `folder`, "-1", "-2"... added to a taken
    name; returns (name, bytes). Nothing is left behind when it fails or is cut short."""
    stem, suffix = os.path.splitext(name)
    for number in range(1000):
        final = f"{stem}-{number}{suffix}" if number else name
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            fd = os.open(folder / final, flags, 0o600)
            break
        except FileExistsError:
            continue
    else:
        raise _bad("too many files with that name")
    written = 0
    try:
        with os.fdopen(fd, "wb") as handle:
            for chunk in chunks:
                written += len(chunk)
                if written > limit:
                    raise _bad(f"the file is larger than the {limit // 1_000_000} MB left for it")
                handle.write(chunk)
        if length is not None and written != length:
            raise _bad("the upload is incomplete")
    except BaseException:
        (folder / final).unlink(missing_ok=True)
        raise
    return final, written


def journal(rec: Agent, kind: str, data: Mapping[str, Any], actor: Actor) -> None:
    ctx = records.context()
    data = {"key": rec.key, **redact.value(dict(data)), "surface": actor.surface}
    scope = ids.ref(rec.host, rec.key)
    ctx.journal.append(
        Event(kind, data, scope=scope, origin=actor.surface, ts=iso(clock=ctx.clock))
    )


def _place(rec: Agent) -> tuple[Path, tuple[str, ...], bool]:
    """(existing base, directories under it, whether that is the agent's own directory)."""
    if rec.cwd and os.path.isabs(rec.cwd) and os.path.isdir(rec.cwd):
        return Path(rec.cwd), (".actl", "uploads"), True
    state = records.context().paths.state_dir
    return state, ("uploads", rec.key), False


def _root(rec: Agent) -> Path | None:
    """The upload directory when there is one that can be trusted."""
    base, parts, _ = _place(rec)
    path = base.joinpath(*parts)
    return path if all(map(plain_dir, (path.parent, path))) else None


def _size(folder: Path) -> int:
    found = (os.lstat(os.path.join(d, n)) for d, _, names in os.walk(folder) for n in names)
    return sum(info.st_size for info in found if stat.S_ISREG(info.st_mode))


def _batches(root: Path | None) -> list[tuple[float, Path, int]]:
    """(mtime, directory, bytes), oldest first."""
    found = root.iterdir() if root else ()
    dirs = [p for p in found if re.fullmatch(BATCH, p.name) and plain_dir(p)]
    return sorted((p.lstat().st_mtime, p, _size(p)) for p in dirs)


def _prune(root: Path | None, older_than_s: float) -> list[str]:
    old = [path for mtime, path, _ in _batches(root) if mtime < time.time() - older_than_s]
    for path in old:
        shutil.rmtree(path, ignore_errors=True)
    return [path.name for path in old]


def upload(
    ref: str | Agent,
    name: str,
    chunks: Iterable[bytes],
    *,
    length: int | None,
    batch: str | None,
    actor: Actor,
) -> Upload:
    rec = records.fetch(ref)
    rails.check(actor, "upload", rec)
    if batch is not None and not re.fullmatch(BATCH, batch):
        raise _bad("not a batch id")
    if length is not None and length > MAX_FILE:
        raise _bad(f"a file may have at most {MAX_FILE // 1_000_000} MB")
    base, parts, in_cwd = _place(rec)
    root = make_dirs(base, *parts)
    if batch is None:
        _prune(root, KEEP_DAYS * 86400)
        batch = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    folder = make_dirs(root, batch)
    used, message = _size(root), _size(folder)
    wanted = max(length or 0, 1)
    if QUOTA - used < wanted:
        oldest = ", ".join(f"{p.name} ({n // 1_000_000} MB)" for _, p, n in _batches(root)[:3])
        raise _bad(
            f"this agent holds {used // 1_000_000} of {QUOTA // 1_000_000} MB of uploads; "
            f"oldest: {oldest}"
        )
    if MAX_MESSAGE - message < wanted:
        raise _bad(f"a message may carry at most {MAX_MESSAGE // 1_000_000} MB of files")
    if in_cwd:
        gitx.exclude(base)
    limit = min(MAX_FILE, MAX_MESSAGE - message, QUOTA - used)
    final, size = store(folder, sanitize_name(name), chunks, limit, length)
    journal(rec, "agent.uploaded", {"name": final, "bytes": size}, actor)
    path = str(folder / final)
    rel = f".actl/uploads/{batch}/{final}" if in_cwd else path
    mime = mimetypes.guess_type(final)[0] or "application/octet-stream"
    return Upload(batch, final, rel, path, size, mime, in_cwd)


def uploads_list(ref: str | Agent) -> tuple[dict[str, Any], ...]:
    """The batches, newest first."""
    out = []
    for mtime, folder, size in reversed(_batches(_root(records.fetch(ref)))):
        found = sorted((p.name, p.lstat()) for p in folder.iterdir())
        files = [{"name": n, "bytes": i.st_size} for n, i in found if stat.S_ISREG(i.st_mode)]
        out.append({"dir": folder.name, "files": files, "bytes": size, "mtime": mtime})
    return tuple(out)


def uploads_gc(ref: str | Agent, *, older_than_s: float, actor: Actor) -> list[str]:
    rec = records.fetch(ref)
    rails.check(actor, "upload", rec)
    return _prune(_root(rec), older_than_s)


def compose(
    text: str, items: Sequence[Mapping[str, Any]], *, ref: str | Agent | None = None
) -> str:
    """`text` with a line per attachment. With `ref` each must be an upload of that agent;
    without it only its shape is checked."""
    if not items:
        return text
    if len(items) > MAX_ATTACHMENTS:
        raise _bad(f"at most {MAX_ATTACHMENTS} files in one message")
    fallback = f"{records.context().paths.state_dir}/uploads/"
    owned = None if ref is None else _rels(records.fetch(ref))
    lines = []
    for item in items:
        rel, size = item.get("rel"), item.get("bytes")
        mime = str(item.get("mime") or "application/octet-stream")
        shaped = isinstance(rel, str) and rel.isprintable() and ".." not in rel.split("/")
        shaped = shaped and bool(REL.fullmatch(rel) or rel.startswith(fallback))
        sized = isinstance(size, int) and size >= 0 and re.fullmatch(r"[\w.+-]+/[\w.+-]+", mime)
        if not (shaped and sized) or (owned is not None and rel not in owned):
            raise _bad("not an attachment of this agent")
        shown = f"{size / 1024:.0f} KB" if size >= 1024 else f"{size} B"
        lines.append(f"- {rel} ({shown}, {mime})")
    head = "[actl] attached files (paths relative to your working directory):"
    body = "\n".join([head, *lines])
    return f"{text.rstrip()}\n\n{body}" if text.strip() else body


def _rels(rec: Agent) -> set[str]:
    """What `Upload.rel` can be for the files this agent has now."""
    root, in_cwd = _root(rec), _place(rec)[2]
    prefix = ".actl/uploads" if in_cwd else str(root)
    return {f"{prefix}/{b['dir']}/{f['name']}" for b in uploads_list(rec) for f in b["files"]}
