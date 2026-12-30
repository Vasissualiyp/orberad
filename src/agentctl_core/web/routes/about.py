"""The licence of the running program, and its source."""

from __future__ import annotations

import gzip
import io
import tarfile
from functools import cache
from importlib import metadata
from pathlib import Path

import agentctl_core
from agentctl_core.kernel.errors import NotFound
from agentctl_core.web.http import Request, Response

PACKAGE = Path(agentctl_core.__file__).resolve().parent


def _beside(name: str) -> Path | None:
    """A file of the project: shipped inside the package, or at the root of a source checkout."""
    for directory in (PACKAGE, PACKAGE.parent.parent):
        path = directory / name
        # the second place counts only when it is this project's root
        checkout = (directory / "src" / "agentctl_core").is_dir()
        if path.is_file() and (directory == PACKAGE or checkout):
            return path
    return None


def _licence_text() -> bytes | None:
    found = _beside("LICENSE")
    if found is not None:
        return found.read_bytes()
    try:
        files = metadata.files("agentctl-core") or []
    except metadata.PackageNotFoundError:
        return None
    for entry in files:
        if entry.name == "LICENSE" and ".dist-info" in str(entry):
            return Path(entry.locate()).read_bytes()
    return None


def _members() -> list[tuple[str, bytes]]:
    found = []
    for path in PACKAGE.rglob("*"):
        parts = path.relative_to(PACKAGE).parts
        hidden = any(p == "__pycache__" or p.startswith(".") for p in parts)
        if not hidden and path.is_file() and not path.is_symlink() and path.suffix != ".pyc":
            found.append(("/".join(("agentctl_core", *parts)), path.read_bytes()))
    present = {name for name, _ in found}
    licence = _licence_text()
    if licence is not None and "agentctl_core/LICENSE" not in present:
        found.append(("LICENSE", licence))
    readme = _beside("README.md")
    if readme is not None and "agentctl_core/README.md" not in present:
        found.append(("README.md", readme.read_bytes()))
    return sorted(found)


@cache
def archive() -> bytes:
    """The same bytes for the same files: sorted, no times, no owners."""
    out = io.BytesIO()
    with (
        gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0) as packed,
        tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as tar,
    ):
        for name, data in _members():
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o644, 0
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def licence(req: Request) -> Response:
    text = _licence_text()
    if text is None:
        raise NotFound("the licence file is missing from this installation")
    return Response(200, text, "text/plain; charset=utf-8")


def source(req: Request) -> Response:
    data = archive()
    return Response.stream(
        iter((data,)),
        content_type="application/gzip",
        size=len(data),
        filename="agentctl-core-source.tar.gz",
    )
