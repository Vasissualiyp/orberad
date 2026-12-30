"""Writing the tree of a fetched commit to disk: every name and size checked first, the files
made from git objects (never a checkout), byte-compiled and read-only. git runs through `gitsafe`.
"""

from __future__ import annotations

import os
import secrets
import shutil
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from agentctl_core.kernel import selfcmd
from agentctl_core.plugins import lock
from agentctl_core.plugins.gitsafe import (
    MAX_OUT,
    GitError,
    full_commit,
    git,
    git_dir,
    run_bounded,
    shown,
)

MAX_FILES = 5000
MAX_FILE = 10 * 1024 * 1024
MAX_TOTAL = 50 * 1024 * 1024
MAX_DEPTH = 20
MAX_NAME = 255


@dataclass(frozen=True)
class _File:
    path: str
    oid: str
    size: int
    executable: bool


def _bad_path(path: str) -> str:
    """Why a path of a tree may not be written, or ""."""
    parts = path.split("/")
    if len(parts) > MAX_DEPTH:
        return f"is deeper than {MAX_DEPTH} directories"
    for part in parts:
        if part in ("", ".", "..") or part.casefold() == ".git":
            return "has a forbidden name"
        if part.startswith("-") or any(c in "\\:" or not c.isprintable() for c in part):
            return "has a forbidden name"
        if len(part.encode()) > MAX_NAME:
            return "has a name that is too long"
        # Byte code that differs from its source would run unseen.
        if part.casefold() == "__pycache__" or part.casefold().endswith((".pyc", ".pyo")):
            return "holds compiled Python"
    if parts[0].casefold() == lock.MARKER:
        return "has the name of the installer's own file"
    return ""


def _files(repo: Path, commit: str) -> list[_File]:
    """Every file of the commit, checked: nothing is read or written before all of it passed."""
    listing = git([git_dir(repo), "ls-tree", "-r", "-z", "--full-tree", "-l", full_commit(commit)])
    found: list[_File] = []
    seen: dict[str, tuple[str, bool]] = {}  # folded name -> (name, is a file)
    total = 0
    for record in listing.split(b"\0")[:-1]:
        meta, _, raw = record.partition(b"\t")
        mode, _, oid, size = meta.decode().split()
        try:
            path = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise GitError(f"not a UTF-8 name: {shown(raw.decode('utf-8', 'replace'))}") from None
        if mode == "120000":
            raise GitError(f"the repository holds a symbolic link: {shown(path)}")
        if mode == "160000":
            raise GitError(f"the repository holds a submodule: {shown(path)}")
        if mode not in ("100644", "100755"):
            raise GitError(f"the repository holds a file of mode {mode}: {shown(path)}")
        if why := _bad_path(path):
            raise GitError(f"{shown(path)} {why}")
        _unique(seen, path)
        total += int(size)
        if int(size) > MAX_FILE:
            raise GitError(f"{shown(path)} is larger than {MAX_FILE // (1024 * 1024)} MB")
        if total > MAX_TOTAL:
            raise GitError(f"the files are larger than {MAX_TOTAL // (1024 * 1024)} MB together")
        if len(found) >= MAX_FILES:
            raise GitError(f"the repository holds more than {MAX_FILES} files")
        found.append(_File(path, oid, int(size), mode == "100755"))
    return found


def _unique(seen: dict[str, tuple[str, bool]], path: str) -> None:
    """Names that differ only in case or form would be one on some file systems."""
    parts = path.split("/")
    for depth in range(1, len(parts) + 1):
        name = "/".join(parts[:depth])
        is_file = depth == len(parts)
        folded = unicodedata.normalize("NFC", name).casefold()
        if folded in seen and (is_file or seen[folded] != (name, is_file)):
            raise GitError(f"two files have the same name: {shown(path)}")
        seen[folded] = (name, is_file)


def export(repo: Path, commit: str, dest: Path) -> str:
    """Write the commit's tree to `dest`, byte-compiled and read-only, and return its digest.

    `dest` appears only complete. One that already holds the same tree is kept.
    """
    dest = Path(dest).absolute()
    files = _files(repo, commit)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".tmp-{secrets.token_hex(4)}"
    tmp.mkdir()
    try:
        _write(repo, tmp, files)
        _compile(tmp)
        digest = lock.tree_digest(tmp)
        (tmp / lock.MARKER).write_text(f"{digest}\n", encoding="ascii")
        _read_only(tmp)
        if not dest.exists():
            tmp.rename(dest)
        elif lock.tree_digest(dest) != digest:
            raise GitError(f"{dest} exists and holds something else")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return digest


def _write(repo: Path, root: Path, files: Sequence[_File]) -> None:
    asked = "".join(f"{f.oid}\n" for f in files).encode()
    data = git([git_dir(repo), "cat-file", "--batch"], input=asked)
    at = 0
    for item in files:
        end = data.find(b"\n", at)
        if data[at:end] != f"{item.oid} blob {item.size}".encode():
            raise GitError(f"the content of {shown(item.path)} could not be read")
        at = end + 1 + item.size + 1
        directory = root
        *parents, name = item.path.split("/")
        for parent in parents:
            directory = directory / parent
            directory.mkdir(exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(directory / name, flags, 0o600), "wb") as handle:
            handle.write(data[end + 1 : at - 1])
            os.fchmod(handle.fileno(), 0o755 if item.executable else 0o644)


def _compile(root: Path) -> None:
    """Byte-compile src/: it runs no code of the plugin, and the read-only tree imports fast.
    A file that does not compile is left for the trial boot to report."""
    if not (root / "src").is_dir():
        return
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPYCACHEPREFIX"}
    argv = selfcmd.module_argv("compileall", "-q", "-j0", str(root / "src"))
    run_bounded(argv, env=env, timeout=120, max_out=MAX_OUT)


def _read_only(root: Path) -> None:
    for directory, _, names in os.walk(root):
        for name in names:
            path = os.path.join(directory, name)
            os.chmod(path, os.lstat(path).st_mode & 0o555)
