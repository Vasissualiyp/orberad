"""The browser files as served: read once at start, hashed and gzipped.

The files of core's bundles live under /static/, those of a plugin under /static/x/<owner>/.
Every file also has an address under /static/b/<build>/, where <build> is the hash of all of
them, so that address can be cached for good. Absolute /static/ references inside JS and CSS are
rewritten to it, so one page never mixes files of two builds.
"""

from __future__ import annotations

import gzip
import hashlib
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from agentctl_core.kernel.contrib import AssetBundle

TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".mjs": "text/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}
COMPRESSIBLE = {".css", ".html", ".js", ".json", ".mjs", ".svg", ".txt"}
REWRITTEN = {".css", ".js", ".mjs"}
SCRIPTS = {".js", ".mjs"}
SDK_ENTRY = "sdk/index.js"
# `import x from '...'`, `export * from '...'` and `import '...'`, over one or several lines.
_IMPORT = re.compile(
    r"""^\s*(?:import|export)\b(?:[^'"`;]*?\bfrom)?\s*(['"])(?P<spec>[^'"]+)\1""", re.M
)


@dataclass(frozen=True)
class Asset:
    path: str  # relative to /static/ ("shell/main.js", "x/<owner>/page.js")
    content_type: str
    body: bytes
    gzipped: bytes | None
    etag: str


def _owner_prefix(owner: str) -> str:
    return "" if owner == "core" else f"x/{owner}/"


def _read(directory: str) -> dict[str, bytes]:
    """The regular files of a bundle directory; hidden ones and links that leave it are left out."""
    root = Path(directory).resolve()
    found: dict[str, bytes] = {}
    for file in sorted(root.rglob("*")):
        relative = file.relative_to(root)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        real = file.resolve()
        if real.is_file() and real.is_relative_to(root):
            found[relative.as_posix()] = real.read_bytes()
    return found


class AssetIndex:
    def __init__(
        self, build: str, assets: dict[str, Asset], bundles: tuple[AssetBundle, ...]
    ) -> None:
        # The instance attribute hides the class method of the same name: AssetIndex.build(...)
        # makes an index, index.build is its build id.
        self.build = build  # type: ignore[method-assign, assignment]
        self.prefix = f"/static/b/{build}/"
        self._assets = assets
        self._bundles = bundles

    @classmethod
    def build(cls, bundles: Sequence[AssetBundle]) -> AssetIndex:
        raw: dict[str, bytes] = {}
        for bundle in bundles:
            prefix = _owner_prefix(bundle.owner)
            for relative, data in _read(bundle.directory).items():
                raw.setdefault(prefix + relative, data)
        digest = hashlib.sha1(usedforsecurity=False)
        for path in sorted(raw):
            for part in (path.encode(), raw[path]):
                digest.update(len(part).to_bytes(8, "big"))
                digest.update(part)
        build = digest.hexdigest()[:10]
        versioned = f"/static/b/{build}/".encode()
        assets = {}
        for path, data in raw.items():
            suffix = posixpath.splitext(path)[1].lower()
            body = data.replace(b"/static/", versioned) if suffix in REWRITTEN else data
            packed = gzip.compress(body, 9, mtime=0) if suffix in COMPRESSIBLE else None
            assets[path] = Asset(
                path,
                TYPES.get(suffix, "application/octet-stream"),
                body,
                packed if packed is not None and len(packed) < len(body) else None,
                f'"{hashlib.sha1(body, usedforsecurity=False).hexdigest()[:16]}"',
            )
        return cls(build, assets, tuple(bundles))

    def get(self, path: str) -> Asset | None:
        """The file at a path below /static/. Only files read at start exist, so nothing else
        can be reached, whatever the path says."""
        return self._assets.get(path)

    def has(self, path: str, owner: str = "core") -> bool:
        """Whether the owner's bundle holds the file."""
        return _owner_prefix(owner) + path in self._assets

    def url(self, path: str, owner: str = "core") -> str:
        return self.prefix + _owner_prefix(owner) + path

    def _of(self, surface: str) -> list[AssetBundle]:
        """The bundles of one surface, core's first."""
        found = [b for b in self._bundles if b.surface == surface]
        return sorted(found, key=lambda b: b.owner != "core")

    def entries(self, surface: str, *, owner: str | None = None) -> list[str]:
        """The addresses of the entry modules; `owner` picks one side ("core" or a plugin)."""
        return [
            self.url(entry, bundle.owner)
            for bundle in self._of(surface)
            if owner is None or bundle.owner == owner
            for entry in bundle.entries
        ]

    def plugin_entries(self, surface: str, page: str = "core") -> list[str]:
        """The entries of the other owners than `page`, the one whose script starts the page."""
        return [
            self.url(entry, bundle.owner)
            for bundle in self._of(surface)
            if bundle.owner not in ("core", page)
            for entry in bundle.entries
        ]

    def css(self, surface: str) -> list[str]:
        return [self.url(path, bundle.owner) for bundle in self._of(surface) for path in bundle.css]

    def permissions(self, surface: str) -> tuple[str, ...]:
        """The browser features the bundles of a surface ask for, each once."""
        found = (name for bundle in self._of(surface) for name in bundle.permissions)
        return tuple(dict.fromkeys(found))

    def import_map(self, surface: str) -> dict[str, dict[str, str]]:
        imports = {}
        if SDK_ENTRY in self._assets:
            imports["@actl/sdk"] = self.url(SDK_ENTRY)
        for bundle in self._of(surface):
            if bundle.owner != "core" and bundle.entries:
                imports[f"@plugin/{bundle.owner}"] = self.url(bundle.entries[0], bundle.owner)
        return {"imports": imports}

    def preload(self, surface: str, also: Sequence[str] = ()) -> list[str]:
        """The addresses of every module the entries of a surface import statically; with `also`
        (core modules), theirs too, after the entries'."""
        start = [
            _owner_prefix(bundle.owner) + entry
            for bundle in self._of(surface)
            for entry in bundle.entries
        ]
        shell = self._closure(start)
        return shell + [path for path in self._closure(list(also)) if path not in shell]

    def _closure(self, start: list[str]) -> list[str]:
        seen = list(dict.fromkeys(p for p in start if p in self._assets))
        for path in seen:  # grows while it is read
            for target in self._imports(path):
                if target not in seen and target in self._assets:
                    seen.append(target)
        return [self.prefix + path for path in seen]

    def _imports(self, path: str) -> list[str]:
        if posixpath.splitext(path)[1] not in SCRIPTS:
            return []
        source = self._assets[path].body.decode("utf-8", "replace")
        found = []
        for match in _IMPORT.finditer(source):
            spec = match["spec"]
            if spec.startswith(self.prefix):
                found.append(spec.removeprefix(self.prefix))
            elif spec == "@actl/sdk":
                found.append(SDK_ENTRY)
            elif spec.startswith(("./", "../")):
                found.append(posixpath.normpath(posixpath.join(posixpath.dirname(path), spec)))
        return found
