"""Resolve the Python packages of all enabled plugins together and install them into one directory.

actl's own environment is never written: the packages go to `<data>/plugins/.python/<key>` with
uv or pip, wheels only (nothing of a package runs while it is installed), with actl's own
versions as constraints.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import itertools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from importlib import metadata
from pathlib import Path
from typing import TextIO

from packaging.requirements import InvalidRequirement, Requirement
from packaging.version import InvalidVersion, Version

from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import ensure_dir
from agentctl_core.plugins import pyenv
from agentctl_core.plugins.gitsafe import redact_url, shown
from agentctl_core.plugins.manifest import Manifest

TIMEOUT_S = 300.0
PRUNE_AGE_S = 3600.0  # a younger directory may belong to an enable that has not written the lock
_RESOLVED = ".resolved.json"
_WHEELS = ("--only-binary", ":all:")  # no build code of a package runs
_CONFLICT = re.compile(
    "No solution found|ResolutionImpossible|conflicting dependencies|No matching distribution"
)
_PINNED = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)")
_HASH = re.compile(r"--hash=(\w+:[0-9a-f]+)")


class _Failed(Exception):
    """The tool ran and refused; the text is its stderr."""


def tool() -> list[str] | None:
    if shutil.which("uv"):
        return ["uv"]
    if importlib.util.find_spec("pip"):
        return [sys.executable, "-m", "pip"]
    return None


def plan(paths: Paths, config: Config, enabled: Sequence[Manifest]) -> dict:
    """Install what is needed and return the lock's "python" value; the lock is not written."""
    by_plugin = {m.id: list(m.python) for m in enabled if m.python}
    if not by_plugin:
        return {}
    base = pyenv.installed(pyenv.base_path(paths))
    wanted = {}
    for plugin_id, texts in by_plugin.items():
        parsed = [_requirement(plugin_id, text) for text in texts]
        missing = [str(r) for r in parsed if _applies(r) and not _satisfied(r, base)]
        if missing:
            wanted[plugin_id] = missing
    requirements = sorted({text for texts in by_plugin.values() for text in texts})
    value = {
        "key": pyenv.key(requirements),
        "dir": None,
        "requirements": requirements,
        "resolved": [],
        "by_plugin": by_plugin,
    }
    if not wanted:
        return value
    final = paths.plugins_dir / ".python" / value["key"]
    needed = sorted({text for texts in wanted.values() for text in texts})
    if _holds(final, value["key"], needed):
        os.utime(final)  # in use again: not for the next prune
    else:
        _build(paths, final, needed=needed, wanted=wanted, base=base, by_plugin=by_plugin)
    value["dir"] = str(final)
    value["resolved"] = json.loads((final / _RESOLVED).read_text(encoding="utf-8"))
    return value


def _requirement(plugin_id: str, text: str) -> Requirement:
    """Parsed, so that nothing but a requirement reaches the file the tool reads."""
    try:
        parsed = Requirement(text)
    except InvalidRequirement:
        parsed = None
    if parsed is None or parsed.url or not text.isprintable():
        raise Refused(
            "python_deps", f"{plugin_id}: not a supported requirement: {shown(redact_url(text))}"
        )
    return parsed


def _applies(requirement: Requirement) -> bool:
    return requirement.marker is None or requirement.marker.evaluate({"extra": ""})


def _satisfied(
    requirement: Requirement,
    found: Mapping[str, metadata.Distribution],
    seen: set[str] | None = None,
) -> bool:
    """Whether `found` already holds it, with what its extras need."""
    name = pyenv.normalise(requirement.name)
    dist = found.get(name)
    if dist is None or not requirement.specifier.contains(dist.version, prereleases=True):
        return False
    seen = set() if seen is None else seen
    for extra in requirement.extras:
        if f"{name}[{extra}]" in seen:
            continue
        seen.add(f"{name}[{extra}]")
        for line in dist.requires or []:
            try:
                more = Requirement(line)
            except InvalidRequirement:
                return False
            marker = more.marker
            only_extra = marker and not marker.evaluate({"extra": ""})
            wanted = only_extra and marker.evaluate({"extra": extra})
            if wanted and not _satisfied(more, found, seen):
                return False
    return True


def _holds(directory: Path, key: str, needed: Sequence[str]) -> bool:
    if not pyenv.complete(directory, key) or not (directory / _RESOLVED).is_file():
        return False
    found = pyenv.installed([str(directory)])
    return all(_satisfied(Requirement(text), found) for text in needed)


def _constraints(base: Mapping[str, metadata.Distribution]) -> str:
    lines = []
    for name, dist in sorted(base.items()):
        try:
            lines.append(f"{name}=={Version(dist.version)}\n")
        except (InvalidVersion, TypeError):
            continue  # the tool could not read the line
    return "".join(lines)


def _build(
    paths: Paths,
    final: Path,
    *,
    needed: Sequence[str],
    wanted: Mapping[str, Sequence[str]],
    base: Mapping[str, metadata.Distribution],
    by_plugin: Mapping[str, Sequence[str]],
) -> None:
    command = tool()
    if command is None:
        names = ", ".join(sorted({Requirement(text).name for text in needed}))
        raise Refused(
            "python_deps",
            f"the plugins need Python packages ({names}); install uv or pip, "
            "or provide them in actl's own environment",
        )
    ensure_dir(final.parent)
    with tempfile.TemporaryDirectory(prefix=".tmp-", dir=final.parent) as temporary:
        scratch = Path(temporary)
        (scratch / "constraints.txt").write_text(_constraints(base), encoding="utf-8")
        site = scratch / "site"
        site.mkdir()
        try:
            resolved = _install(command, scratch, needed, site)
        except _Failed as failed:
            raise _explain(
                command,
                scratch,
                output=str(failed),
                paths=paths,
                wanted=wanted,
                by_plugin=by_plugin,
            ) from None
        (site / _RESOLVED).write_text(json.dumps(resolved), encoding="utf-8")
        (site / pyenv.COMPLETE).write_text(final.name + "\n", encoding="ascii")
        _put(site, final, scratch, needed)


def _put(site: Path, final: Path, scratch: Path, needed: Sequence[str]) -> None:
    """Make `site` the directory `final`, unless another builder (an enable in another process)
    has put one there that holds what is needed: that one stays, a server may use it already."""
    if _holds(final, final.name, needed):
        return
    if final.exists():  # unfinished or incomplete: set aside, deleted with the scratch
        final.rename(scratch / "old")
    try:
        site.rename(final)
    except OSError:  # the other builder came between
        if not _holds(final, final.name, needed):
            raise


def _run(argv: Sequence[str], scratch: Path) -> None:
    # cwd is the scratch directory: the caller's may hold a uv.toml that names another index,
    # or a pip/ that `python -m` would import.
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            argv,
            cwd=scratch,
            # PIP_USER, or `user = true` in pip.conf, makes pip refuse --target.
            env=os.environ | {"PIP_USER": "0"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=errors,
            start_new_session=True,
        )
        try:
            code = process.wait(timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise Refused(
                "python_deps",
                f"installing Python packages did not finish within {TIMEOUT_S:g} s",
            ) from None
        finally:
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        if code:
            errors.seek(0)
            raise _Failed(errors.read(65536).decode("utf-8", "replace"))


def _argv(command: list[str], scratch: Path, requirements: Sequence[str]) -> list[str]:
    """The call that resolves: uv compiles; pip installs (the caller adds where to)."""
    given = scratch / "req.in"
    given.write_text("".join(f"{text}\n" for text in requirements), encoding="utf-8")
    constrained = ("-c", str(scratch / "constraints.txt"))
    if command[-1] == "pip":
        quiet = ("--no-input", "--disable-pip-version-check")
        return [*command, "install", *_WHEELS, *quiet, *constrained, "-r", str(given)]
    pinned = ("--python", sys.executable, *_WHEELS, "--generate-hashes", *constrained)
    return [*command, "pip", "compile", *pinned, "-o", str(scratch / "resolved.txt"), str(given)]


def _install(
    command: list[str], scratch: Path, needed: Sequence[str], site: Path
) -> list[dict[str, object]]:
    resolving = _argv(command, scratch, needed)
    if command[-1] == "pip":
        report = scratch / "report.json"
        _run([*resolving, "--target", str(site), "--report", str(report)], scratch)
        return _from_report(report)
    _run(resolving, scratch)
    resolved = scratch / "resolved.txt"
    into = ("--python", sys.executable, "--target", str(site), *_WHEELS)
    exactly = ("--require-hashes", "--no-deps", "-r", str(resolved))
    _run([*command, "pip", "install", *into, *exactly], scratch)
    return _from_pins(resolved.read_text(encoding="utf-8"))


def _from_pins(text: str) -> list[dict[str, object]]:
    out: list[dict] = []
    for line in text.splitlines():
        pin = _PINNED.match(line)
        if pin:
            out.append({"name": pyenv.normalise(pin[1]), "version": pin[2], "hashes": []})
        if out and not line.lstrip().startswith("#"):
            out[-1]["hashes"] += _HASH.findall(line)
    return out


def _from_report(report: Path) -> list[dict[str, object]]:
    out = []
    for item in json.loads(report.read_text(encoding="utf-8"))["install"]:
        archive = item.get("download_info", {}).get("archive_info", {})
        out.append(
            {
                "name": pyenv.normalise(item["metadata"]["name"]),
                "version": item["metadata"]["version"],
                "hashes": [
                    f"{kind}:{digest}" for kind, digest in archive.get("hashes", {}).items()
                ],
            }
        )
    return out


def _probe(command: list[str], scratch: Path, requirements: Sequence[str]) -> str:
    """ "" when the requirements resolve together, else the tool's words. Installs nothing."""
    argv = _argv(command, scratch, requirements)
    if command[-1] == "pip":
        argv += ["--dry-run", "--target", str(scratch / "probe")]
    try:
        _run(argv, scratch)
    except _Failed as failed:
        return str(failed)
    return ""


def _first_line(text: str, scratch: Path) -> str:
    """The resolver's own summary, safe to show: an index URL may carry a token."""
    text = text.replace(f"{scratch}{os.sep}", "")
    lines = [line.strip(" \t×╰─▶│") for line in text.splitlines()]
    lines = [line for line in lines if line] or ["no reason given"]
    at = next((i for i, line in enumerate(lines) if line.startswith("ERROR:")), 0)
    picked = lines[at]
    # uv's first line says only that it failed; the next one says why.
    if picked.endswith((":", "when resolving dependencies")):
        picked = " ".join([picked, *(x.removeprefix("cause: ") for x in lines[at + 1 : at + 2])])
    return shown(redact_url(picked), 300)


def _explain(
    command: list[str],
    scratch: Path,
    *,
    output: str,
    paths: Paths,
    wanted: Mapping[str, Sequence[str]],
    by_plugin: Mapping[str, Sequence[str]],
) -> Refused:
    """Name who is in conflict: each plugin alone first, then pairs, the changed ones first."""
    failure = "the plugins' Python packages could not be installed"
    if not _CONFLICT.search(output):
        return Refused("python_deps", f"{failure}: {_first_line(output, scratch)}")
    from agentctl_core.plugins import lock

    before = lock.read(paths)["python"].get("by_plugin", {})
    order = sorted(wanted, key=lambda i: before.get(i) == by_plugin[i])

    def conflict(who: str, words: str) -> Refused:
        return Refused("python_deps", f"{who}: {_first_line(words, scratch)}")

    for one in order:
        failed = _probe(command, scratch, wanted[one])
        if not failed:
            continue
        # Without the constraints: a package nobody can get is not a conflict with actl's.
        (scratch / "constraints.txt").write_text("", encoding="utf-8")
        if _probe(command, scratch, wanted[one]):
            return conflict(f"the Python packages of {one} could not be installed", failed)
        return conflict(f"the Python packages of {one} conflict with actl's own packages", failed)
    for one, other in itertools.combinations(order, 2):
        failed = _probe(command, scratch, [*wanted[one], *wanted[other]])
        if failed:
            return conflict(f"the Python packages of {one} conflict with those of {other}", failed)
    return conflict(f"the Python packages of {', '.join(order)} conflict with each other", output)


def prune(paths: Paths) -> list[str]:
    """Delete packages directories the lock no longer names; none while a server may use them."""
    from agentctl_core.plugins import lock, status

    root = paths.plugins_dir / ".python"
    if not root.is_dir() or status.running_state(paths) is not None:
        return []
    keep = lock.read(paths)["python"].get("key")
    gone = []
    for child in sorted(root.iterdir()):
        if child.name == keep or child.is_symlink() or not child.is_dir():
            continue
        if time.time() - child.stat().st_mtime > PRUNE_AGE_S:
            shutil.rmtree(child)
            gone.append(str(child))
    return gone


def cmd_sync(args: argparse.Namespace, out: TextIO) -> int:
    from agentctl_core.plugins import loader, lock, ops, status

    paths, config = args.booted.paths, args.booted.config
    value = plan(paths, config, ops.enabled_manifests(loader.discover(paths, config)))
    lock.update(paths, lambda data: {**data, "python": value})
    prune(paths)
    restart = status.running_state(paths) is not None
    if args.json:
        print(json.dumps({"python": value, "restart": restart}), file=out)
        return 0
    if not value:
        text = "no plugin needs Python packages"
    elif value["dir"] is None:
        text = "actl's own environment has every package the plugins need"
    else:
        count = len(value["resolved"])
        text = (
            f"{count} Python package{'' if count == 1 else 's'} for {', '.join(value['by_plugin'])}"
        )
    print(text + ("; restart the server to apply" if restart else ""), file=out)
    return 0
