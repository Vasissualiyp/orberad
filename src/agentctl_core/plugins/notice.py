"""The notice a person agrees to before a plugin is installed or updated.

Everything in it comes from the author, so every value is made unable to add, hide or reorder a
line before it is shown. Of a fetched commit only plugin.toml is read; no plugin code is involved.
"""

from __future__ import annotations

import hashlib
import shutil
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentctl_core import INTERFACE_VERSION
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import gitsafe, index, loader, lock, manifest
from agentctl_core.plugins.gitsafe import Source
from agentctl_core.plugins.manifest import Manifest, Need

WARNING = (
    "A plugin is code that runs as you, with all your rights: it can read and change your files,",
    "run programs and use the network. Install only plugins whose authors you trust.",
)
SUBJECTS = 50
SHOWN_SUBJECTS = 10
# Changes of these are what a person must look at again.
_IMPORTANT = ("requires.", "python", "system.", "uses.", "entry.")


def build(
    kind: str,
    m: Manifest,
    *,
    source: dict,
    info: dict,
    installed: Mapping[str, str],
    present: Callable[[str], bool],
    update: dict | None = None,
    known: Callable[[str], bool] | None = None,
) -> dict:
    """The Notice (JSON) of the manifest `m`.

    `info` is {"commit", "date", "subject", "manifest_sha"} (all None for a linked directory),
    `installed` maps ids to versions, `known` says whether an index can give a missing plugin.
    """
    plugins = []
    for other, spec in m.requires.items():
        have = installed.get(other)
        ok = have is not None and manifest.fits(have, spec)
        plugins.append({"id": other, "range": spec, "have": have, "ok": ok})
    commands = [
        {
            "name": c.name,
            "reason": c.reason,
            "optional": c.optional,
            "present": present(c.name),
            "check": list(c.check),
        }
        for c in m.commands
    ]
    notice = {
        "kind": kind,
        "id": m.id,
        "name": m.name,
        "version": m.version,
        "source": dict(source),
        "commit": info.get("commit"),
        "date": info.get("date"),
        "subject": info.get("subject"),
        "manifest_sha": info.get("manifest_sha"),
        "requires": {
            "core": m.core,
            "core_ok": manifest.fits(INTERFACE_VERSION, m.core),
            "plugins": plugins,
        },
        "python": list(m.python),
        "commands": commands,
        "services": [
            {"name": s.name, "reason": s.reason, "setting": s.setting, "optional": s.optional}
            for s in m.services
        ],
        "uses": {key: list(values) for key, values in m.uses.items()},
        "update": update,
    }
    notice["warnings"] = _warnings(notice, known)
    notice["notice_id"] = notice_id(notice)
    notice["lines"] = lines(notice)
    return notice


def notice_id(notice: dict) -> str:
    """Binds what was shown: url, ref, commit and the manifest's own bytes."""
    source = notice["source"]
    parts = (
        source.get("url") or source.get("path"),
        source.get("ref"),
        notice.get("commit"),
        notice.get("manifest_sha"),
    )
    whole = "\0".join(str(part or "") for part in parts)
    return "n-" + hashlib.sha256(whole.encode()).hexdigest()[:16]


def _warnings(notice: dict, known: Callable[[str], bool] | None) -> list[str]:
    out = []
    update = notice["update"]
    if update and update["rewritten"]:
        old, new = update["from"]["commit"][:7], notice["commit"][:7]
        out.append(f"History was rewritten: {old} is not an ancestor of {new}")
    if update and update["downgrade"]:
        out.append(f"The version goes down: {update['from']['version']} -> {notice['version']}")
    for c in notice["commands"]:
        if not c["present"]:
            out.append("Missing command: " + _with(c["name"], c["reason"]))
    for p in notice["requires"]["plugins"]:
        if p["have"] is None:
            add = f": actl plugin add {p['id']}" if known and known(p["id"]) else ""
            out.append(f"Requires {p['id']}, which is not installed{add}")
    return out


def lines(notice: dict) -> list[str]:
    """The exact text shown; a field with nothing to say has no line."""
    source = notice["source"]
    out = [f'Plugin {notice["id"]} "{_safe(notice["name"])}" {_safe(notice["version"])}']
    if source.get("kind") == "linked":
        path = _safe(source["path"])
        where = f"linked {path} (not pinned: loads whatever is in that directory)"
        out.append(_field("Source", where))
    else:
        ref = _safe(source.get("ref") or "") or "default branch"
        out.append(_field("Source", f"{_safe(source['url'])} (ref {ref})"))
        out.append(_field("Commit", notice["commit"]))
        dated = f'{_date(notice["date"])}  "{_safe(notice["subject"] or "")}"'
        out.append(" " * 10 + dated.lstrip())
    if notice["update"]:
        out += _update_lines(notice)
    out += [_field(label, text) for label, text in _declared(notice) if text]
    out += [_field("Warning", _safe(warning)) for warning in notice["warnings"]]
    return [*out, *WARNING]


def _declared(notice: dict) -> list[tuple[str, str]]:
    requires = notice["requires"]
    needs = [f"core {requires['core'] or 'any'}"]
    for p in requires["plugins"]:
        have = f"installed {p['have']}" if p["have"] else "not installed"
        needs.append(f"{p['id']} {p['range'] or 'any'} ({have})")
    commands = [
        ("" if c["present"] else "missing: ")
        + _with(c["name"], c["reason"], c["check"] and f"runs {' '.join(c['check'])}")
        for c in notice["commands"]
    ]
    services = [
        _with(s["name"], s["reason"], s["setting"] and f"needs setting {s['setting']}")
        for s in notice["services"]
    ]
    uses = [f"{key}: {', '.join(v)}" for key, v in notice["uses"].items() if v]
    python = ", ".join(notice["python"])
    if python:
        python += " (installed into the plugins' own directory, never into actl's)"
    fields = [
        ("Requires", "; ".join(needs)),
        ("Python", python),
        ("Commands", "; ".join(commands)),
        ("Services", "; ".join(services)),
        ("Uses, as its author says (not checked or enforced)", "; ".join(uses)),
    ]
    return [(label, _safe(text)) for label, text in fields]


def _update_lines(notice: dict) -> list[str]:
    update = notice["update"]
    old = update["from"]
    subjects = update["subjects"]
    count = f"{len(subjects)}{' or more' if update.get('more') else ''}"
    move = f"{_safe(old['version'])} {old['commit'][:7]} -> "
    out = [_field("Update", move + f"{_safe(notice['version'])} {notice['commit'][:7]}")]
    out.append(_field("Changes", f"{count} commit{'' if count == '1' else 's'}"))
    out += [" " * 10 + f"- {_safe(s)}" for s in subjects[:SHOWN_SUBJECTS]]
    for change in update["changes"]:
        mark = "! " if change["important"] else ""
        was, now = (_value(change[key]) for key in ("old", "new"))
        out.append(_field("Manifest", f"{mark}{_safe(change['key'])}: {was} -> {now}"))
    files = update["files"]
    if files.get("unknown"):
        text = "unknown: the installed commit is not in the fetched history"
    else:
        text = "{added} added, {changed} changed, {removed} removed".format(**files)
    return [*out, _field("Files", text)]


def changes(old: Manifest | None, new: Manifest) -> list[dict]:
    """[{"key", "old", "new", "important"}]; with no readable old one everything is new."""
    before = _flat(old) if old else {}
    after = _flat(new)
    out = []
    for key in sorted(before.keys() | after.keys()):
        was, now = before.get(key), after.get(key)
        if was != now:
            important = key.startswith(_IMPORTANT)
            out.append({"key": key, "old": was, "new": now, "important": important})
    return out


def _flat(m: Manifest) -> dict[str, str]:
    """The manifest as key -> text; what is absent has no key. `version` is shown apart."""
    out = {
        "name": m.name,
        "description": m.description,
        "license": m.license,
        "homepage": m.homepage or None,
        "requires.core": m.core,
        "python": ", ".join(m.python) or None,
        "system.commands": "; ".join(map(_need, m.commands)) or None,
        "system.services": "; ".join(map(_need, m.services)) or None,
        "entry.python": m.entry,
        "entry.node": m.node_entry or None,
    }
    out |= {f"requires.{other}": spec for other, spec in m.requires.items()}
    out |= {f"optional.{other}": spec for other, spec in m.optional.items()}
    out |= {f"uses.{key}": ", ".join(values) or None for key, values in m.uses.items()}
    return {key: value for key, value in out.items() if value is not None}


def _need(need: Need) -> str:
    check = need.check and f"runs {' '.join(need.check)}"
    setting = need.setting and f"needs setting {need.setting}"
    return _with(need.name, need.reason, need.optional and "optional", setting, check)


def _field(label: str, text: str) -> str:
    return f"{label + ':':<9} {text}"


def _value(value: str | None) -> str:
    if value is None:
        return "none"
    return _safe(value) or "any"


def _date(value: Any) -> str:
    try:
        when = datetime.fromisoformat(value).astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        return ""
    return when.strftime("%Y-%m-%d %H:%M UTC")


def _with(name: str, *notes: Any) -> str:
    inside = "; ".join(n for n in notes if n)
    return f"{name} ({inside})" if inside else name


def _safe(value: str) -> str:
    """One line of printable text: no escape, direction override, run of spaces or pile of
    combining marks (which some terminals draw over the lines above and below)."""
    out, marks = [], 0
    for c in " ".join(value.split()):
        kind = unicodedata.category(c)
        marks = marks + 1 if kind[0] == "M" else 0
        if kind[0] != "C" and marks <= 2:
            out.append(c)
    return "".join(out)


# From a fetched commit to a person's answer.


def git_entry(paths: Paths, plugin_id: str) -> dict:
    manifest.check_id(plugin_id)  # it names directories
    entry = lock.entry(paths, plugin_id)
    if entry is None:
        raise NotFound(f"no installed plugin {plugin_id!r}")
    if entry.get("source", {}).get("kind") != "git":
        raise Refused("bad_request", f"{plugin_id} was not installed from git")
    return entry


def describe(
    paths: Paths,
    config: Config,
    repo: Path,
    source: Source,
    commit: str,
    *,
    kind: str,
    index_id: str,
) -> dict:
    """The notice of a fetched commit, of which only plugin.toml is read."""
    try:
        blob = gitsafe.read_blob(repo, commit, manifest.FILE)
    except gitsafe.GitError as error:
        why = f"no readable {manifest.FILE} at the top of the repository: {error}"
        raise Refused("bad_request", why) from None
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("bad_request", f"{manifest.FILE} is not UTF-8") from None
    m = manifest.parse(text, root=repo)
    if index_id and m.id != index_id:
        raise Refused("plugin_conflict", f"expected {index_id}, the repository holds {m.id}")
    found = loader.discover(paths, config)
    shown_source = {"kind": "git", "url": source.url, "ref": source.ref}
    change = None
    if kind == "add":
        _check_new(found, m.id, source.url)
    else:
        entry = git_entry(paths, m.id)
        if entry["source"]["url"] != source.url:
            raise Refused("plugin_conflict", f"{m.id} is installed from another source")
        change = _update_of(paths, repo, m, entry, commit)
    info = gitsafe.commit_info(repo, commit)
    info["manifest_sha"] = hashlib.sha256(blob).hexdigest()
    return build(
        kind,
        m,
        source=shown_source,
        info=info,
        installed={f.id: f.manifest.version for f in found if f.manifest},
        present=lambda name: shutil.which(name) is not None,
        update=change,
        known=lambda other: index.offered(paths, config, other) is not None,
    )


def _check_new(found: Sequence[loader.Found], plugin_id: str, url: str) -> None:
    for item in found:
        if item.id != plugin_id:
            continue
        where = item.source.get("url") or item.source.get("path") or item.source.get("kind")
        if item.source.get("url") == url:
            why = f"{plugin_id} is already installed; use actl plugin update {plugin_id}"
        else:
            why = f"{plugin_id} is already installed from {where}, not {url}; remove it first"
        raise Refused("plugin_conflict", why)


def _update_of(paths: Paths, repo: Path, m: Manifest, entry: dict, commit: str) -> dict:
    """What an update changes, from the installed tree to the fetched commit."""
    old = entry["commit"]
    subjects, rewritten = gitsafe.subjects(repo, old, commit, SUBJECTS + 1)
    try:
        files = gitsafe.changed_files(repo, old, commit)
    except gitsafe.GitError:  # the installed commit is gone with a rewritten history
        files = {"added": 0, "changed": 0, "removed": 0, "list": [], "unknown": True}
    try:
        before = manifest.read(lock.tree_dir(paths, m.id, old))
    except (ActlError, OSError, ValueError):
        before = None
    version = entry.get("version", "")
    return {
        "from": {"commit": old, "version": version},
        "subjects": subjects[:SUBJECTS],
        "more": len(subjects) > SUBJECTS,
        "rewritten": rewritten,
        "downgrade": _numbers(m.version) < _numbers(version),
        "changes": changes(before, m),
        "files": files,
    }


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def agreed(repo: Path, shown: dict) -> Manifest:
    """The manifest of the notice's commit, only if it is the one that was shown."""
    again = Refused("notice_changed", "the source changed or is gone; show the notice again")
    try:
        blob = gitsafe.read_blob(repo, shown["commit"], manifest.FILE)
    except gitsafe.GitError:
        raise again from None
    same = hashlib.sha256(blob).hexdigest() == shown["manifest_sha"]
    if not same or notice_id(shown) != shown["notice_id"]:
        raise again
    m = manifest.parse(blob.decode("utf-8"), root=repo)
    if m.id != shown["id"]:
        raise again
    return m
