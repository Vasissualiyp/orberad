"""Reading and checking a plugin's plugin.toml; plugin ids and version ranges.

Nothing here imports plugin code. Standard library only: it runs at boot.
"""

from __future__ import annotations

import json
import re
import tomllib
import unicodedata
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from agentctl_core.kernel.errors import ActlError
from agentctl_core.kernel.services import _fits

FILE = "plugin.toml"
MAX_BYTES = 64 * 1024
ID_RE = re.compile(r"[a-z][a-z0-9-]{0,39}\Z")
VERSION_RE = re.compile(r"\d+\.\d+\.\d+\Z", re.ASCII)
# Owners of the built-ins, names used by commands and [plugins] keys, and tests/sample_ext.
RESERVED: frozenset[str] = frozenset(
    {"core", "unknown", "fixture", "web", "actl", "agentctl", "plugin", "plugins", "extra"}
    | {"disabled", "paths", "indexes", "python", "trial_timeout_s", "import_warn_s"}
    | {"sample-a", "sample-b"}
)
_TOP = {"manifest", "id", "name", "version", "description", "license", "homepage"} | {
    "requires",
    "optional",
    "python",
    "system",
    "entry",
    "uses",
}
_USES = ("network", "files", "programs")
_ENTRY = re.compile(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*):[A-Za-z_]\w*", re.ASCII)
_DEPENDENCY = re.compile(r"""[A-Za-z0-9][A-Za-z0-9._\-\[\],<>=!~ ;:'"()@/+*]*""")


class ManifestError(ActlError):
    code = "manifest"


@dataclass(frozen=True)
class Need:
    """A program or service a plugin needs, from [system]."""

    name: str
    reason: str = ""
    optional: bool = False
    check: tuple[str, ...] = ()  # commands only
    setting: str = ""  # services only


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    version: str
    description: str
    license: str
    homepage: str
    core: str  # range over the interface version
    requires: dict[str, str]  # plugin id -> range, core not included
    optional: dict[str, str]
    python: tuple[str, ...]
    commands: tuple[Need, ...]
    services: tuple[Need, ...]
    entry: str
    node_entry: str  # "" when absent
    uses: dict[str, tuple[str, ...]]
    root: Path
    warnings: tuple[str, ...]


def package_name(plugin_id: str) -> str:
    return "actl_" + plugin_id.replace("-", "_")


def check_id(plugin_id: str, *, reserved: bool = True) -> None:
    if not isinstance(plugin_id, str) or not ID_RE.match(plugin_id):
        raise ManifestError(f"not a plugin id ([a-z][a-z0-9-]*, at most 40): {plugin_id!r}")
    if reserved and plugin_id in RESERVED:
        raise ManifestError(f"the plugin id {plugin_id!r} is reserved")


def fits(version: str, spec: str) -> bool:
    """Whether a version satisfies a range such as ">=1.2,<2"; "" and "*" are any."""
    try:
        return _fits(version, "" if spec.strip() == "*" else spec)
    except ValueError as error:
        raise ManifestError(str(error)) from error


class _Checker:
    """Typed access to the parsed TOML; every error names the file and the key."""

    def __init__(self, file: str) -> None:
        self.file = file

    def fail(self, key: str, why: str) -> ManifestError:
        return ManifestError(f"{self.file}: {key}: {why}")

    def table(self, data: Mapping, key: str, name: str = "", *, required: bool = False) -> dict:
        name = name or key
        if key not in data:
            if required:
                raise self.fail(name, "is required")
            return {}
        if not isinstance(data[key], dict):
            raise self.fail(name, "must be a table")
        return data[key]

    def text(
        self,
        data: Mapping,
        key: str,
        name: str = "",
        *,
        limit: int = 0,
        required: bool = True,
        empty: bool = False,
    ) -> str:
        name = name or key
        if key not in data:
            if required:
                raise self.fail(name, "is required")
            return ""
        return self.string(data[key], name, limit=limit, empty=empty)

    def string(self, value: Any, name: str, *, limit: int = 0, empty: bool = False) -> str:
        if not isinstance(value, str):
            raise self.fail(name, "must be a string")
        if not empty and not value.strip():
            raise self.fail(name, "must not be empty")
        if limit and len(value) > limit:
            raise self.fail(name, f"is longer than {limit} characters")
        # These strings are shown in the trust notice: no escape or direction codes.
        if any(unicodedata.category(c)[0] == "C" or c in "  " for c in value):
            raise self.fail(name, "must not contain control characters")
        return value

    def array(self, data: Mapping, key: str, name: str, *, most: int = 0) -> list:
        value = data.get(key, [])
        if not isinstance(value, list):
            raise self.fail(name, "must be an array")
        if most and len(value) > most:
            raise self.fail(name, f"has more than {most} entries")
        return value

    def flag(self, data: Mapping, key: str, name: str) -> bool:
        value = data.get(key, False)
        if not isinstance(value, bool):
            raise self.fail(name, "must be true or false")
        return value

    def range(self, value: Any, name: str) -> str:
        spec = self.string(value, name, limit=100, empty=True)
        try:
            fits("0.0.0", spec)
        except ManifestError as error:
            raise self.fail(name, str(error)) from error
        return spec


def parse(text: str, *, root: Path, file: str = FILE) -> Manifest:
    check = _Checker(file)
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as error:
        raise ManifestError(f"{file}: not valid TOML: {error}") from error
    if "manifest" not in data:
        raise check.fail("manifest", "is required")
    if type(data["manifest"]) is not int or data["manifest"] != 1:
        raise check.fail("manifest", "must be 1")
    plugin_id = check.text(data, "id")
    try:
        check_id(plugin_id)
    except ManifestError as error:
        raise check.fail("id", str(error)) from error
    version = check.text(data, "version")
    if not VERSION_RE.match(version):
        raise check.fail("version", "must be MAJOR.MINOR.PATCH")
    core, requires, optional = _relations(check, data, plugin_id)
    system = check.table(data, "system")
    entry, node_entry = _entries(check, data, plugin_id)
    uses, unknown_uses = _uses(check, data)
    unknown = [key for key in data if key not in _TOP] + unknown_uses
    return Manifest(
        id=plugin_id,
        name=check.text(data, "name", limit=60),
        version=version,
        description=check.text(data, "description", limit=200),
        license=check.text(data, "license", limit=80),
        homepage=_homepage(check, data),
        core=core,
        requires=requires,
        optional=optional,
        python=_dependencies(check, data),
        commands=_needs(check, system, "commands"),
        services=_needs(check, system, "services"),
        entry=entry,
        node_entry=node_entry,
        uses=uses,
        root=Path(root),
        warnings=tuple(f"{file}: unknown key {key!r}" for key in unknown),
    )


def _homepage(check: _Checker, data: dict) -> str:
    if "homepage" not in data:
        return ""
    url = check.text(data, "homepage", limit=400)
    try:
        parts = urlsplit(url)
    except ValueError as error:
        raise check.fail("homepage", "must be an https URL") from error
    if parts.scheme != "https" or not parts.hostname or " " in url:
        raise check.fail("homepage", "must be an https URL")
    return url


def _relations(check: _Checker, data: dict, plugin_id: str) -> tuple[str, dict, dict]:
    """The core range, the hard and the soft requirements."""
    requires = dict(check.table(data, "requires", required=True))
    if "core" not in requires:
        raise check.fail("requires.core", "is required")
    core = check.range(requires.pop("core"), "requires.core")
    optional = check.table(data, "optional")
    out = []
    for table, items in (("requires", requires), ("optional", optional)):
        for other, spec in items.items():
            name = f"{table}.{other}"
            if other == "core" or not ID_RE.match(other):
                raise check.fail(name, "is not a plugin id")
            if other == plugin_id:
                raise check.fail(name, "a plugin cannot name itself")
            check.range(spec, name)
        out.append(dict(items))
    return core, out[0], out[1]


def _dependencies(check: _Checker, data: dict) -> tuple[str, ...]:
    table = check.table(data, "python")
    name = "python.dependencies"
    found = check.array(table, "dependencies", name, most=30)
    for item in found:
        check.string(item, name, limit=200)
        if "@" in item or "://" in item:
            raise check.fail(name, f"direct URL requirements are not supported: {item!r}")
        if "--" in item or not _DEPENDENCY.fullmatch(item):
            raise check.fail(name, f"not a requirement: {item!r}")
    return tuple(found)


def _needs(check: _Checker, system: dict, kind: str) -> tuple[Need, ...]:
    command = kind == "commands"
    out = []
    for index, item in enumerate(check.array(system, kind, f"system.{kind}")):
        name = f"system.{kind}[{index}]"
        if isinstance(item, str):
            out.append(Need(check.string(item, name)))
            continue
        if not isinstance(item, dict):
            raise check.fail(name, "must be a name or a table")
        argv: list = []
        setting = ""
        if command and "check" in item:
            argv = check.array(item, "check", f"{name}.check")
            if not argv:
                raise check.fail(f"{name}.check", "must not be empty")
            for word in argv:
                check.string(word, f"{name}.check")
        elif not command:
            setting = check.text(item, "setting", f"{name}.setting", required=False)
        out.append(
            Need(
                name=check.text(item, "name", f"{name}.name"),
                reason=check.text(item, "reason", f"{name}.reason", limit=120),
                optional=check.flag(item, "optional", f"{name}.optional"),
                check=tuple(argv),
                setting=setting,
            )
        )
    return tuple(out)


def _entries(check: _Checker, data: dict, plugin_id: str) -> tuple[str, str]:
    table = check.table(data, "entry", required=True)
    package = package_name(plugin_id)
    out = []
    for key in ("python", "node"):
        name = f"entry.{key}"
        value = check.text(table, key, name, required=key == "python")
        if key in table:
            found = _ENTRY.fullmatch(value)
            if not found:
                raise check.fail(name, 'must be "module:attribute"')
            if found[1] != package and not found[1].startswith(package + "."):
                raise check.fail(name, f"the module must be {package} or inside it")
        out.append(value)
    return out[0], out[1]


def _uses(check: _Checker, data: dict) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    """The declared uses and the unknown keys of [uses]."""
    table = check.table(data, "uses")
    out = {}
    for key in _USES:
        items = check.array(table, key, f"uses.{key}", most=20)
        for item in items:
            check.string(item, f"uses.{key}", limit=120)
        out[key] = tuple(items)
    return out, [f"uses.{key}" for key in table if key not in _USES]


def read(root: Path) -> Manifest:
    """root/plugin.toml, at most 64 KiB of UTF-8."""
    path = Path(root) / FILE
    try:
        # A pipe or device in place of the file would block or never end.
        if path.exists() and not path.is_file():
            raise ManifestError(f"{path}: not a file")
        with path.open("rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
    except OSError as error:
        raise ManifestError(f"{path}: cannot read: {error.strerror}") from error
    if len(raw) > MAX_BYTES:
        raise ManifestError(f"{path}: larger than 64 KiB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ManifestError(f"{path}: not UTF-8") from error
    return parse(text, root=Path(root), file=str(path))


def to_dict(m: Manifest) -> dict:
    """The JSON form: tuples as lists, root as a string."""
    return json.loads(json.dumps(asdict(m), default=str))
