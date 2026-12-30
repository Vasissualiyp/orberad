"""`actl plugin new`: a small working plugin from the files in template/."""

from __future__ import annotations

from importlib import metadata
from pathlib import Path
from typing import Any

import agentctl_core
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.kernel.paths import expand_user

TEMPLATE = Path(__file__).resolve().parent / "template"
SUFFIX = ".tmpl"
PACKAGE_DIR = "__package__"  # the template's folder that takes the plugin's package name
DOTTED = ("gitignore",)  # stored without the dot: the source archive leaves out dot files


def new(plugin_id: str, directory: Path | None) -> dict[str, Any]:
    """Write the plugin into `directory` (default ./actl-<id>); {"dir", "files"}."""
    from agentctl_core.plugins import manifest

    manifest.check_id(plugin_id)
    target = Path(expand_user(directory or f"actl-{plugin_id}")).absolute()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise Refused("bad_request", f"{target} exists and is not an empty directory")
    package = manifest.package_name(plugin_id)
    values = {
        "id": plugin_id,
        "package": package,
        "name": plugin_id.replace("-", " ").title(),
        "year": iso()[:4],
    }
    files = {"LICENSE": _licence()}
    for source in sorted(TEMPLATE.rglob(f"*{SUFFIX}")):
        relative = source.relative_to(TEMPLATE).as_posix().removesuffix(SUFFIX)
        text = source.read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace("{{" + key + "}}", value)
        if relative in DOTTED:
            relative = f".{relative}"
        files[relative.replace(PACKAGE_DIR, package)] = text.encode("utf-8")
    for relative, data in files.items():
        file = target / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    return {"dir": str(target), "files": sorted(files)}


def _licence() -> bytes:
    """The base's own licence text: beside the sources, or in the installed distribution."""
    package = Path(agentctl_core.__file__).resolve().parent
    for directory in (package, package.parent.parent):
        if (directory / "LICENSE").is_file():
            return (directory / "LICENSE").read_bytes()
    try:
        for entry in metadata.files("agentctl-core") or []:
            if entry.name == "LICENSE" and ".dist-info" in str(entry):
                return Path(entry.locate()).read_bytes()
    except metadata.PackageNotFoundError:
        pass
    raise ActlError("the licence file is missing from this installation")
