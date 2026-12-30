"""`actl hook install|uninstall|status --global`: hooks for Claude Code sessions not started by
actl. Only entries tagged as ours are ever added or removed."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shlex
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, TextIO

from agentctl_core.agents.start import HOOK_ARGV
from agentctl_core.cli import fields, output
from agentctl_core.harness.claude import launch
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import require_home

MODULE = "agentctl_core.hook"  # the tag: a command of ours names it and ends with --global


def settings_file() -> Path:
    home = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(home) if home else require_home() / ".claude") / "settings.json"


def _ours(hook: Any) -> bool:
    command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
    return MODULE in command and command.endswith("--global")


def load(path: Path) -> tuple[str, dict[str, Any]]:
    """(text as it is, its settings); a file that is not understood is refused, never rewritten."""
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except FileNotFoundError:
        return "", {}
    except (OSError, ValueError, RecursionError) as error:
        raise Refused("bad_request", f"cannot read {path}: {error}") from None
    hooks = data.get("hooks", {}) if isinstance(data, dict) else None
    if not isinstance(hooks, dict) or not all(isinstance(v, list) for v in hooks.values()):
        raise Refused("bad_request", f"{path} is not a settings file this command understands")
    return text, data


def tagged(data: dict[str, Any]) -> list[tuple[str, str]]:
    """(event, command) of every entry of ours."""
    return [
        (event, hook["command"])
        for event, entries in data.get("hooks", {}).items()
        for entry in entries
        if isinstance(entry, dict)
        for hook in entry.get("hooks") or ()
        if _ours(hook)
    ]


def without_ours(data: dict[str, Any]) -> dict[str, Any]:
    """A copy without our hooks; what only they filled goes too."""
    hooks = {}
    for event, entries in data.get("hooks", {}).items():
        kept = []
        for entry in entries:
            inner = entry.get("hooks") if isinstance(entry, dict) else None
            if not inner or not any(map(_ours, inner)):
                kept.append(entry)
            elif others := [hook for hook in inner if not _ours(hook)]:
                kept.append({**entry, "hooks": others})
        if kept or not entries:
            hooks[event] = kept
    if data.get("hooks") and not hooks:
        return {key: value for key, value in data.items() if key != "hooks"}
    return {**data, "hooks": hooks} if "hooks" in data else dict(data)


def with_ours(data: dict[str, Any]) -> dict[str, Any]:
    result = without_ours(data)
    hooks = dict(result.get("hooks", {}))
    ours = launch.hook_settings(HOOK_ARGV)["hooks"]
    # a person's session does not know which state directory this program uses
    home = os.environ.get("ACTL_HOME")
    prefix = f"ACTL_HOME={shlex.quote(os.path.abspath(home))} " if home else ""
    for event, entries in ours.items():
        for entry in entries:
            for hook in entry["hooks"]:
                hook["command"] = prefix + hook["command"] + " --global"
        hooks[event] = [*hooks.get(event, []), *entries]
    return {**result, "hooks": hooks}


def _indent(text: str) -> int:
    """The indentation the person's file uses, so that a change touches only what it must."""
    found = re.search(r"^\{\s*\n( +)\S", text)
    return len(found[1]) if found else 2


def write(path: Path, text: str) -> None:
    """Back up what is there, then replace it in one step. A symlink stays a symlink."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = path.resolve()
    mode = 0o600
    if target.exists():
        mode = stat.S_IMODE(target.stat().st_mode)
        backup = path.with_name(f"{path.name}.actl-backup-{time.strftime('%Y%m%d-%H%M%S')}")
        # O_EXCL: a second change within one second keeps the first, older backup
        if not backup.exists():
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(target.read_bytes())
    fd, temporary = tempfile.mkstemp(prefix=".settings-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(text)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def run(args: argparse.Namespace, out: TextIO) -> int:
    if not args.global_:
        why = "nothing to do: hooks are injected per agent; --global installs them for every "
        raise Refused("bad_request", why + "Claude session")
    if args.harness != "claude":
        raise Refused("unsupported", "global hooks exist for Claude Code only")
    path = settings_file()
    old, data = load(path)
    if args.kind == "status":
        found = tagged(data)
        entries = [{"event": event, "command": command} for event, command in found]
        report = {"file": str(path), "changed": False, "diff": "", "entries": entries}
        lines = [f"{event}: {command}" for event, command in found]
        return fields.emit(args, out, report, lines or [f"no global hooks in {path}"])
    new = (with_ours if args.kind == "install" else without_ours)(data)
    changed, diff, text = new != data, "", ""
    if changed:
        text = json.dumps(new, indent=_indent(old), ensure_ascii=False) + "\n"
        lines = difflib.unified_diff(old.splitlines(), text.splitlines(), str(path), str(path))
        diff = "".join(line.rstrip("\n") + "\n" for line in lines)
    report = {"file": str(path), "changed": changed, "diff": diff}
    if not args.json:
        fields.emit(args, out, None, [diff or "no change"])
    if changed:
        if not args.yes:
            if args.json and sys.stdin.isatty():
                print(output.clean(diff, lines=True), file=sys.stderr)
            out.flush()
            if not fields.confirm(f"Change {path}?"):
                return fields.cancelled(args, "not changed")
        if load(path)[0] != old:  # Claude Code writes this file too
            raise Refused("stale", f"{path} changed meanwhile; nothing was written")
        write(path, text)
    return fields.emit(args, out, report) if args.json else output.EXIT_OK
