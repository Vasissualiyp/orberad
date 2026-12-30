"""The command lines of `actl plugin add|update|rollback`; who may run them is checked before
(cli/plugin.py). What they do is in install.py."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from typing import TextIO

from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import asking, gitsafe, manifest, ops
from agentctl_core.plugins.gitsafe import Source
from agentctl_core.plugins.install import (
    check_updates,
    fetch_notice,
    git_ids,
    install,
    rollback,
    update,
)


def _trial(paths: Paths) -> ops.Trial:
    from agentctl_core.plugins import trial

    return trial.runner(paths)


def _source_of(args: argparse.Namespace, paths: Paths, config: Config) -> tuple[Source, str]:
    """(source, id the index gave or ""): SOURCE is an index id or a git URL."""
    text = args.source
    if not manifest.ID_RE.match(text):
        return gitsafe.parse_source(text, ref=args.ref, allow_local=True), ""
    from agentctl_core.plugins import index

    index.refresh(paths, config)
    url = index.url_of(paths, config, text)
    if url is None:
        raise NotFound(f"no index knows a plugin {text!r}; give a git URL")
    # An index is someone else's file: it never names a path on this machine.
    return gitsafe.parse_source(url, ref=args.ref, allow_local=False), text


def _say(args: argparse.Namespace, out: TextIO, data: dict, lines: list[str]) -> None:
    if args.json:
        print(json.dumps(data), file=out)
    elif lines:
        asking.show(lines, out)


def _again(args: argparse.Namespace, verb: str, target: str, shown: dict) -> str:
    """The command that installs exactly what `shown` shows: it refuses another notice."""
    words = ["actl", "plugin", verb, target, *(["--ref", args.ref] if args.ref else [])]
    words += ["--force"] if getattr(args, "force", False) else []
    return shlex.join([*words, "--yes", "--expect", shown["notice_id"]])


def _expected(args: argparse.Namespace, shown: dict) -> None:
    """--expect: the notice fetched now must be the one the person looked at."""
    if args.expect and shown["notice_id"] != args.expect:
        why = (
            f"the source now gives notice {shown['notice_id']}, not {args.expect}: it changed "
            "since you looked; nothing was installed, look at it again"
        )
        raise Refused("notice_changed", why, notice=shown)


def _restart(done: dict) -> str:
    return "; restart the server to apply" if done.get("restart") else ""


def cmd_add(args: argparse.Namespace, out: TextIO) -> int:
    paths, config = args.booted.paths, args.booted.config
    source, index_id = _source_of(args, paths, config)
    shown = fetch_notice(paths, config, source, index_id=index_id)
    _expected(args, shown)
    again = _again(args, "add", args.source, shown)
    if not asking.agree(
        shown, "Install this plugin?", yes=args.yes, as_json=args.json, again=again
    ):
        raise Refused("confirm_required", "not installed")
    done = install(paths, config, shown, trial=_trial(paths), force=args.force)
    data = {"added": done["id"], "notice": shown, "restart": done["restart"]}
    text = f"added {done['id']} {done['version']} ({done['commit'][:7]})"
    _say(args, out, data, [text + _restart(done)])
    return 0


def cmd_update(args: argparse.Namespace, out: TextIO) -> int:
    paths, config = args.booted.paths, args.booted.config
    ids = list(dict.fromkeys(args.ids)) or git_ids(paths)
    if args.ref and len(ids) != 1:
        raise Refused("bad_request", "--ref needs exactly one plugin")
    if args.expect and len(ids) != 1:
        raise Refused("bad_request", "--expect names the notice of one plugin: give exactly one id")
    found: list[dict] = []
    updated: list[str] = []
    failed: list[dict] = []
    text: list[str] = []
    declined = False
    for plugin_id in ids:
        try:
            fresh = check_updates(paths, config, [plugin_id], ref=args.ref)
            if args.expect and not fresh:
                raise Refused(
                    "notice_changed", f"{plugin_id} has no update now; nothing was changed"
                )
            for shown in fresh:
                found.append(shown)
                _expected(args, shown)
                question, again = f"Update {plugin_id}?", _again(args, "update", plugin_id, shown)
                if args.check:
                    text += shown["lines"]
                elif asking.agree(shown, question, yes=args.yes, as_json=args.json, again=again):
                    done = update(paths, config, shown, trial=_trial(paths))
                    updated.append(plugin_id)
                    text.append(f"updated {plugin_id} to {done['version']}" + _restart(done))
                else:
                    declined = True
                    text.append(f"not updated: {plugin_id}")
        except ActlError as error:
            if len(ids) == 1:
                raise
            failed.append({"id": plugin_id, "error": str(error)})
            print(f"{plugin_id}: {gitsafe.shown(str(error), 400)}", file=sys.stderr)
    if declined and not updated:
        raise Refused("confirm_required", "not updated")
    data = {"updates": found, "updated": updated} | ({"failed": failed} if failed else {})
    _say(args, out, data, text or ([] if failed else ["nothing to update"]))
    return 1 if failed else 0


def cmd_rollback(args: argparse.Namespace, out: TextIO) -> int:
    paths, config = args.booted.paths, args.booted.config
    done = rollback(paths, config, args.id, to=args.to, trial=_trial(paths))
    text = f"{done['id']}: {done['from'][:7]} -> {done['to'][:7]}" + _restart(done)
    _say(args, out, done, [text])
    return 0
