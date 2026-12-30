"""`actl plugin push ID HOST`: copy an installed plugin to another machine, and the node
operations `plugin.receive` and `plugin.list` that answer there.

It goes over the person's own ssh login, which can already run anything on that machine as them.
The receiving side still refuses agents, believes nothing about the archive and runs none of it.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import hashlib
import io
import json
import re
import secrets
import shutil
import stat
import zipfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from agentctl_core.kernel import config as configs
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.errors import bad_request as _bad
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore, ensure_dir
from agentctl_core.plugins import (
    asking,
    gitsafe,
    gittree,
    install,
    loader,
    lock,
    manifest,
    status,
)

MAX_ZIP = 2560 * 1024  # 2.5 MB; in base64 it still fits one node request
TIMEOUT_S = 60.0
_DATE = (1980, 1, 1, 0, 0, 0)
_HEX40 = re.compile(r"[0-9a-f]{40}\Z")


@dataclass(frozen=True)
class _File:
    path: str
    executable: bool
    data: bytes


def _shipped(path: str) -> bool:
    """What a pushed plugin consists of: no static files, no tests."""
    top, _, rest = path.partition("/")
    if not rest:
        return path == manifest.FILE or path.startswith("LICENSE")
    return top == "src" and path.endswith(".py")


def _digest(files: list[_File]) -> str:
    """`lock.tree_digest` of these files once written."""
    lines = []
    for item in sorted(files, key=lambda f: f.path.encode()):
        content = hashlib.sha256(item.data).hexdigest()
        mode = "755" if item.executable else "644"
        lines.append(f"{mode} {content} {item.path}\n".encode())
    return f"sha256:{hashlib.sha256(b''.join(lines)).hexdigest()}"


# The sending side.


def _collect(root: Path) -> list[_File]:
    """The shipped files of a tree; a link among them would take in a file from elsewhere."""
    found = [p for p in root.iterdir() if _shipped(p.name)]
    source = root / "src"
    if source.is_symlink():
        raise _bad(f"{source} is a symbolic link")
    found += [p for p in source.rglob("*") if "__pycache__" not in p.relative_to(root).parts]
    out, total = [], 0
    for path in found:
        name = path.relative_to(root).as_posix()
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise _bad(f"{name} is a symbolic link")
        if not stat.S_ISREG(info.st_mode) or not _shipped(name):
            continue
        if why := gittree._bad_path(name):
            raise _bad(f"{ascii(name)[:200]} {why}")
        total += info.st_size
        if info.st_size > gittree.MAX_FILE or total > gittree.MAX_TOTAL:
            raise _too_large()
        out.append(_File(name, bool(info.st_mode & stat.S_IXUSR), path.read_bytes()))
    return sorted(out, key=lambda f: f.path.encode())


def _too_large() -> Refused:
    return _bad("the plugin is larger than 2.5 MB")


def _archive(files: list[_File]) -> bytes:
    """The same bytes for the same files, whenever and wherever it is made."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for item in files:
            info = zipfile.ZipInfo(item.path, _DATE)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | (0o755 if item.executable else 0o644)) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, item.data)
    if out.tell() > MAX_ZIP:
        raise _too_large()
    return out.getvalue()


def _tree_of(paths: Paths, config: Config, plugin_id: str) -> tuple[Path, str]:
    """(the tree to send, its commit or "" for a linked directory)."""
    manifest.check_id(plugin_id)
    found = next((f for f in loader.discover(paths, config) if f.id == plugin_id), None)
    if found is None:
        raise NotFound(f"no plugin {plugin_id!r}")
    kind = found.source.get("kind")
    if kind not in ("git", "linked"):
        raise _bad(f"only a plugin installed from git or linked can be pushed, not {kind}")
    if found.state == "conflict" or found.manifest is None:
        raise _bad(f"{plugin_id} cannot be pushed: {found.reason}")
    if kind == "linked":
        return found.root, ""
    if lock.tree_digest(found.root) != lock.entry(paths, plugin_id)["tree"]:
        raise _bad(f"the files of {plugin_id} are not the ones installed")
    return found.root, found.commit


def build(paths: Paths, config: Config, plugin_id: str) -> dict:
    """The payload of `plugin.receive`."""
    root, commit = _tree_of(paths, config, plugin_id)
    files = _collect(root)
    text = next((f.data for f in files if f.path == manifest.FILE), None)
    if text is None:
        raise _bad(f"{root} has no {manifest.FILE}")
    m = _manifest(text, plugin_id)
    digest = _digest(files)
    return {
        "id": plugin_id,
        "version": m.version,
        # A linked directory has no commit; its content names the version on the other side.
        "commit": commit or digest.removeprefix("sha256:")[:40],
        "tree_py": digest,
        "zip_b64": base64.b64encode(_archive(files)).decode("ascii"),
        "manifest_sha": hashlib.sha256(text).hexdigest(),
    }


def _manifest(data: bytes, plugin_id: str) -> manifest.Manifest:
    if len(data) > manifest.MAX_BYTES:
        raise _bad(f"{manifest.FILE} is larger than 64 KiB")
    try:
        m = manifest.parse(data.decode("utf-8"), root=Path())
    except UnicodeDecodeError:
        raise _bad(f"{manifest.FILE} is not UTF-8") from None
    if m.id != plugin_id:
        raise _bad(f"{manifest.FILE} says id {m.id}, not {plugin_id}")
    return m


def cmd_push(args: argparse.Namespace, out: TextIO) -> int:
    """`actl plugin push`; cli/plugin.py has refused agents before this runs."""
    paths, config = args.booted.paths, args.booted.config
    payload = build(paths, config, args.id)
    payload["actor"] = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
    what = f"{args.id} {payload['version']} ({payload['commit'][:12]})"
    shown = {"lines": [f"Push:     {what}", f"To:       {args.host}"]}
    if not asking.agree(shown, "Push this plugin?", yes=args.yes, as_json=args.json):
        raise Refused("confirm_required", "not pushed")
    from agentctl_core.hosts import node  # only here: see interfaces section 2

    node.call(args.host, "plugin.receive", payload, timeout=TIMEOUT_S)
    done = {"pushed": args.id, "host": args.host, "commit": payload["commit"]}
    done["version"] = payload["version"]
    line = f"pushed {what} to {args.host}; restart its server to apply"
    print(json.dumps(done) if args.json else line, file=out)
    return 0


# The receiving side: everything in the payload is checked, and nothing of it is run.


def _require_person(actor: Any) -> None:
    """An agent with an ssh key must not install code by sending this itself."""
    if not (
        isinstance(actor, Mapping)
        and actor.get("human") is True
        and actor.get("agent") is None
        and actor.get("role") == "owner"
        and isinstance(actor.get("surface"), str)
        and not actor["surface"].startswith("plugin:")
    ):
        raise Refused("human_only", "only a person can push a plugin")


def receive(payload: dict) -> dict:
    """Node op `plugin.receive`."""
    _require_person(payload.get("actor"))
    keys = ("id", "version", "commit", "tree_py", "zip_b64", "manifest_sha", "from")
    if not all(isinstance(payload.get(key), str) for key in keys):
        raise _bad(f"a push names {', '.join(keys)}")
    plugin_id, commit = payload["id"], payload["commit"]
    manifest.check_id(plugin_id)  # it names directories
    if not _HEX40.match(commit):
        raise _bad("the commit is not 40 hex digits")
    files = _unpack(payload["zip_b64"])
    if _digest(files) != payload["tree_py"]:
        raise _bad("the files do not match their digest")
    text = next((f.data for f in files if f.path == manifest.FILE), None)
    if text is None or hashlib.sha256(text).hexdigest() != payload["manifest_sha"]:
        raise _bad(f"{manifest.FILE} is missing or not the one described")
    m = _manifest(text, plugin_id)
    if m.version != payload["version"]:
        raise _bad(f"{manifest.FILE} says version {m.version}, not {payload['version']}")
    paths = Paths.from_env()
    _store(paths, configs.load(paths), payload, files)
    # The switch is made: old trees that cannot be cleared away now do not undo it.
    with contextlib.suppress(ActlError, OSError):
        install.prune(paths)
    return {"id": plugin_id, "commit": commit, "version": m.version}


def _unpack(text: str) -> list[_File]:
    """The files of the archive, each name and size checked before it is read."""
    if len(text) > MAX_ZIP * 4 // 3 + 4:
        raise _too_large()
    try:
        data = base64.b64decode(text, validate=True)
        if len(data) > MAX_ZIP:
            raise _too_large()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _members(archive)
    except (
        binascii.Error,
        zipfile.BadZipFile,
        zlib.error,
        ValueError,
        RuntimeError,  # an encrypted member
        NotImplementedError,  # an unknown compression
        EOFError,
    ):
        raise _bad("the archive cannot be read") from None


def _members(archive: zipfile.ZipFile) -> list[_File]:
    infos = archive.infolist()
    if len(infos) > gittree.MAX_FILES:
        raise _bad(f"more than {gittree.MAX_FILES} files")
    seen: dict[str, tuple[str, bool]] = {}
    total = 0
    for info in infos:
        name = info.filename
        why = gittree._bad_path(name) or ("" if _shipped(name) else "is not part of a push")
        if why:
            raise _bad(f"{ascii(name)[:200]} {why}")
        # Other methods cannot be read with a limit.
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise _bad("the archive uses an unknown compression")
        if stat.S_IFMT(info.external_attr >> 16) != stat.S_IFREG:
            raise _bad(f"{ascii(name)[:200]} is not a regular file")
        try:
            gittree._unique(seen, name)  # the same rules as for a tree from git
        except gitsafe.GitError as error:
            raise _bad(str(error)) from None
        total += info.file_size
        if info.file_size > gittree.MAX_FILE or total > gittree.MAX_TOTAL:
            raise _too_large()
    return [_member(archive, info) for info in infos]


def _member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> _File:
    # read() without a size would inflate whatever is there, however much the header says.
    with archive.open(info) as handle:
        data = handle.read(info.file_size + 1)
    return _File(info.filename, bool(info.external_attr >> 16 & stat.S_IXUSR), data)


def _store(paths: Paths, config: Config, payload: dict, files: list[_File]) -> None:
    """Write the tree, then the lock entry, unless the id belongs to another source."""
    plugin_id, commit, digest = payload["id"], payload["commit"], payload["tree_py"]
    source = {"kind": "pushed", "from": payload["from"]}
    ensure_dir(paths.plugins_dir)
    with JsonStore(paths.plugins_dir / "install").lock():  # as install and prune do
        entry = lock.entry(paths, plugin_id)
        configured = any(
            f.id == plugin_id and f.source.get("kind") == "config"
            for f in loader.discover(paths, config)
        )
        if configured or (entry and entry.get("source") != source):
            raise Refused(
                "plugin_conflict",
                f"{plugin_id} is already installed here from another source; remove it first",
            )
        _write(lock.tree_dir(paths, plugin_id, commit), files, digest)
        lock.put(
            paths,
            plugin_id,
            {
                "source": source,
                "commit": commit,
                "tree": digest,
                "version": payload["version"],
                # Whoever switched it off here keeps it off: a push only brings the files.
                "enabled": bool(entry["enabled"]) if entry else True,
                "installed": iso(),
                "trial": None,
            },
        )


def _write(dest: Path, files: list[_File], digest: str) -> None:
    """`dest` appears only complete and read-only; one with the same files is kept."""
    if dest.exists():
        if lock.tree_digest(dest) != digest:
            raise _bad(f"{dest} exists and holds something else")
        return
    ensure_dir(dest.parent)
    tmp = dest.parent / f".tmp-{secrets.token_hex(4)}"
    tmp.mkdir()
    try:
        for item in files:
            *parents, name = item.path.split("/")
            directory = tmp
            for parent in parents:
                directory = directory / parent
                directory.mkdir(exist_ok=True)
            with (directory / name).open("xb") as handle:
                handle.write(item.data)
            (directory / name).chmod(0o755 if item.executable else 0o644)
        (tmp / lock.MARKER).write_text(f"{digest}\n", encoding="ascii")
        gittree._read_only(tmp)
        tmp.rename(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def listing(payload: dict) -> dict:
    """Node op `plugin.list`."""
    paths = Paths.from_env()
    running = status.running_state(paths)
    rows = status.rows(paths, configs.load(paths), running=running)
    keys = ("id", "version", "commit", "state")
    return {"plugins": [{key: row.get(key) for key in keys} for row in rows]}
