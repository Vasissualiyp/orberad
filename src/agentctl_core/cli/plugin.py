"""`actl plugin`: install, enable, disable and remove plugins, and look at them.

No plugin is imported by this command (entry.py boots it without them), so it also works when a
plugin is broken.
"""

from __future__ import annotations

import argparse
import functools
import importlib
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from agentctl_core.cli import output
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import expand_user

# the subcommands that change what runs: a person's only
MUTATING = frozenset(
    {"add", "enable", "disable", "update", "rollback", "remove", "sync", "push"},
)


def _opt(*flags: str, **how: Any) -> tuple:
    return flags, how


_YES = _opt("--yes", action="store_true", help="do not ask")
_FORCE = _opt("--force", action="store_true", help="although a needed command is missing")
_CASCADE = _opt("--cascade", action="store_true", help="also the plugins that depend on it")
_ID_ARG = _opt("id", metavar="ID")
_IDS = _opt("ids", nargs="+", metavar="ID")
_EXPECT = _opt(
    "--expect",
    default="",
    metavar="NOTICE_ID",
    help="install only if the notice is still this one (the id a look without a terminal gave)",
)

# name -> (help, arguments)
SUBCOMMANDS: dict[str, tuple[str, tuple]] = {
    "add": (
        "install a plugin from a directory, a git URL or an index",
        (_opt("source", metavar="SOURCE"), _opt("--ref", default=""), _YES, _FORCE, _EXPECT),
    ),
    "ls": ("list the plugins", ()),
    "info": (
        "show one plugin",
        (_ID_ARG, _opt("--check", action="store_true", help="run its command checks")),
    ),
    "enable": ("switch plugins on", (_IDS, _FORCE, _CASCADE)),
    "disable": ("switch plugins off", (_IDS, _CASCADE)),
    "update": (
        "update plugins installed from git",
        (
            _opt("ids", nargs="*", metavar="ID"),
            _opt("--check", action="store_true", help="only show what would change"),
            _YES,
            _opt("--ref", default=""),
            _EXPECT,
        ),
    ),
    "rollback": ("go back to an earlier version", (_ID_ARG, _opt("--to", default=""))),
    "remove": (
        "remove a plugin",
        (
            _ID_ARG,
            _opt("--purge", action="store_true", help="also its state and saved settings"),
            _CASCADE,
            _YES,
        ),
    ),
    "sync": ("install the Python packages the plugins need", ()),
    "check": (
        "check a plugin, installed or in a directory",
        (_opt("target", nargs="?", metavar="ID|PATH"),),
    ),
    "new": ("start a new plugin", (_ID_ARG, _opt("dir", nargs="?", metavar="DIR"))),
    "search": ("search the plugin indexes", (_opt("word", metavar="WORD"),)),
    "push": (
        "copy a plugin to another machine",
        (_ID_ARG, _opt("host", metavar="HOST"), _YES),
    ),
}

# subcommands whose module is imported only when they run
RUNNERS = {
    "add": "agentctl_core.plugins.installcmd:cmd_add",
    "update": "agentctl_core.plugins.installcmd:cmd_update",
    "rollback": "agentctl_core.plugins.installcmd:cmd_rollback",
    "sync": "agentctl_core.plugins.pydeps:cmd_sync",
    "search": "agentctl_core.plugins.index:cmd_search",
    "push": "agentctl_core.plugins.push:cmd_push",
}


class PluginCommand:
    def configure(self, parser: argparse.ArgumentParser) -> None:
        subparsers = parser.add_subparsers(
            dest="sub",
            metavar="SUBCOMMAND",
            required=True,
            parser_class=functools.partial(type(parser), out=getattr(parser, "out", None)),
        )
        for name, (text, arguments) in SUBCOMMANDS.items():
            sub = subparsers.add_parser(name, help=text, description=text)
            for flags, how in arguments:
                sub.add_argument(*flags, **how)

    def run(self, args: argparse.Namespace, out: TextIO) -> int:
        if args.sub in MUTATING:
            _refuse_agents(args.sub)
        if args.sub == "add" and _is_path(args.source):
            return _link(args, out)
        if args.sub in RUNNERS:
            module, _, name = RUNNERS[args.sub].partition(":")
            return getattr(importlib.import_module(module), name)(args, out)
        return getattr(self, f"_{args.sub}")(args, out)

    def _ls(self, args: argparse.Namespace, out: TextIO) -> int:
        from agentctl_core.plugins import status

        paths = args.booted.paths
        running = status.running_state(paths)
        rows = status.rows(paths, args.booted.config, running=running)
        if running:
            safe, why = bool(running.get("safe")), running.get("safe_reason") or ""
        else:
            safe = os.environ.get("ACTL_SAFE") == "1"
            why = "ACTL_SAFE=1" if safe else ""
        data = {"plugins": rows, "running": running is not None, "safe": safe, "safe_reason": why}
        lines = _table(rows)
        if safe:
            lines.append(f"Safe mode: {why}")
        return _emit(args, out, data, lines or ["no plugins"])

    def _info(self, args: argparse.Namespace, out: TextIO) -> int:
        from agentctl_core.plugins import loader, manifest, status

        paths, config = args.booted.paths, args.booted.config
        running = status.running_state(paths)
        row = status.row(paths, config, args.id, running=running)
        # None for a plugin that was removed while the server still runs it
        found = next((f for f in loader.discover(paths, config) if f.id == args.id), None)
        declared = found.manifest if found else None
        # A check runs a program the author names: not for a plugin that is switched off.
        off = found and (not found.enabled or found.id in config.get("plugins.disabled", []))
        if args.check and declared and not off:
            now = status.missing_needs(declared, {}, run_checks=True)
            row["missing"]["commands"] = now["commands"]
        data = {
            **row,
            "manifest": manifest.to_dict(declared) if declared else None,
            "root": str(found.root) if found else "",
        }
        lines = _details(data)
        if args.check and off:
            lines.append("its checks were not run: it is disabled")
        return _emit(args, out, data, lines)

    def _enable(self, args: argparse.Namespace, out: TextIO) -> int:
        from agentctl_core.plugins import ops

        paths, config = args.booted.paths, args.booted.config
        done = ops.enable(
            paths,
            config,
            args.ids,
            force=args.force,
            cascade=args.cascade,
            trial=_trial(paths),
        )
        return _emit(args, out, done, [_changed("enabled", done)])

    def _disable(self, args: argparse.Namespace, out: TextIO) -> int:
        from agentctl_core.plugins import ops

        done = ops.disable(args.booted.paths, args.booted.config, args.ids, cascade=args.cascade)
        return _emit(args, out, done, [_changed("disabled", done)])

    def _remove(self, args: argparse.Namespace, out: TextIO) -> int:
        from agentctl_core.cli import fields
        from agentctl_core.plugins import ops

        if not args.yes:
            if not sys.stdin.isatty():
                raise Refused(
                    "confirm_required", "not a terminal, so nothing can be asked: use --yes"
                )
            if not fields.confirm(f"Remove {output.clean(args.id)}?"):
                return fields.cancelled(args, "not removed")
        done = ops.remove(
            args.booted.paths,
            args.booted.config,
            args.id,
            purge=args.purge,
            cascade=args.cascade,
        )
        lines = [f"removed {done['removed']}" + _restart(done)]
        if done["kept"]:
            lines.append(f"kept while the server uses them: {', '.join(done['kept'])}")
        if "config" in done:
            lines.append(done["config"])
        return _emit(args, out, done, lines)

    def _check(self, args: argparse.Namespace, out: TextIO) -> int:
        from agentctl_core.plugins import lint

        done = lint.check(args.booted.paths, args.booted.config, args.target)
        lines = [f"{p['level']}: {p['text']}" for p in done["problems"]]
        _emit(args, out, done, [*lines, "ok" if done["ok"] else "not ok"])
        return output.EXIT_OK if done["ok"] else output.EXIT_ERROR

    def _new(self, args: argparse.Namespace, out: TextIO) -> int:
        from agentctl_core.plugins import scaffold

        done = scaffold.new(args.id, Path(args.dir) if args.dir else None)
        return _emit(args, out, done, [f"created {args.id} in {done['dir']}"])


COMMAND = PluginCommand()


def _refuse_agents(sub: str) -> None:
    from agentctl_core.agents import rails

    if rails.cli_actor().agent is not None:
        raise Refused("inside_agent", f"an agent cannot run `actl plugin {sub}`; ask the person")


def _is_path(source: str) -> bool:
    """A directory to link; anything else is an index id or a git URL."""
    if source.startswith(("/", "./", "../", "~")):
        return True
    return os.path.isdir(expand_user(source))


def _link(args: argparse.Namespace, out: TextIO) -> int:
    from agentctl_core.plugins import ops

    if args.ref or args.expect:
        why = "--ref and --expect are for git sources; a directory is used as it is"
        raise Refused("bad_request", why)
    paths = args.booted.paths
    done = ops.link(
        paths,
        args.booted.config,
        Path(args.source),
        yes=args.yes,
        force=args.force,
        trial=_trial(paths),
        as_json=args.json,
    )
    notice = done["notice"]
    line = f"added {done['added']} {notice['version']} (linked)" + _restart(done)
    return _emit(args, out, done, [line])


def _trial(paths: Any) -> Callable[..., dict]:
    from agentctl_core.plugins import trial

    return trial.runner(paths)


def _emit(args: argparse.Namespace, out: TextIO, data: Any, lines: list[str]) -> int:
    if args.json:
        output.emit_json(out, data)
    else:
        for line in lines:
            print(output.clean(line), file=out)
    return output.EXIT_OK


def _restart(done: dict) -> str:
    return "; restart the server to apply" if done.get("restart") else ""


def _changed(verb: str, done: dict) -> str:
    if not done["changed"]:
        return "nothing to change"
    return f"{verb} {', '.join(done['changed'])}" + _restart(done)


def _source(row: dict) -> str:
    source = row["source"]
    kind = source.get("kind", "")
    if kind == "git":
        return f"git {source.get('url', '')}@{(row.get('commit') or '')[:7]}"
    return f"{kind} {source.get('path') or source.get('from') or ''}".rstrip()


def _note(row: dict) -> str:
    notes = [row.get("reason") or ""]
    missing = [c["name"] for c in row["missing"]["commands"] if not c.get("optional")]
    if missing:
        notes.append(f"missing: {', '.join(missing)}")
    if row.get("restart") and "restart to apply" not in notes:
        notes.append("restart to apply")
    return "; ".join(filter(None, notes))


def _table(rows: list[dict]) -> list[str]:
    cells = [
        [output.clean(str(v or "")) for v in (r["id"], r["version"], r["state"], _source(r))]
        + [output.clean(_note(r))]
        for r in rows
    ]
    widths = [max((output.width(line[i]) for line in cells), default=0) for i in range(4)]
    return ["  ".join([*map(output.pad, line[:4], widths), line[4]]).rstrip() for line in cells]


def _details(data: dict) -> list[str]:
    needs = ", ".join(
        f"{n['id']} {n['range']}" + ("" if n["ok"] else " (not satisfied)")
        for n in data["requires"]
    )
    missing = data["missing"]
    fields = [
        ("Plugin", f'{data["id"]} "{data.get("name") or ""}" {data.get("version") or ""}'),
        ("About", data.get("description")),
        ("Licence", data.get("license")),
        ("State", ": ".join(filter(None, (data["state"], data.get("reason"))))),
        ("Source", _source(data)),
        ("Directory", data["root"]),
        ("Requires", needs),
        ("Commands missing", ", ".join(c["name"] for c in missing["commands"])),
        ("Python missing", ", ".join(missing["python"])),
        ("Needed by", ", ".join(data.get("dependants") or ())),
        ("Restart", "needed to apply" if data.get("restart") else ""),
    ]
    return [f"{label}: {value}" for label, value in fields if value]
