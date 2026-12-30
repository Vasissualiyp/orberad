"""`actl history`: what happened in the fleet, from every machine's journal."""

from __future__ import annotations

import argparse
import importlib
import sys
from datetime import datetime
from typing import TextIO

from agentctl_core.agents import records
from agentctl_core.cli import output
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.model.types import TimelineEvent
from agentctl_core.timeline import groupmap, remote

BUDGET_S = 30.0  # for this machine's index to reach its journal's end
SINCE_MAX_S = 400 * 86400
LIMIT = 100
# what, given beside --rebuild-index, asks for an answer too
_ASKS = ("target", "group", "host", "since", "until", "kinds", "limit", "here")


def line(event: TimelineEvent) -> str:
    summary = importlib.import_module("agentctl_core.timeline.derive").summary
    when = datetime.fromtimestamp(parse(event.ts)).strftime("%Y-%m-%d %H:%M:%S")
    who = output.clean(event.ref or event.host or "-")
    return f"{when}  {who}  {output.clean(event.kind)}  {output.clean(summary(event))}"


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("target", nargs="?", metavar="TARGET", help="an agent")
        parser.add_argument("--group", help="the agents of a group (id or name)")
        parser.add_argument("--host", help="one machine")
        parser.add_argument("--since", help="30m, 24h (the default) or 7d")
        parser.add_argument("--until", metavar="ISO", help="end of the window (default now)")
        parser.add_argument("--kinds", help="event kinds, separated by commas")
        parser.add_argument("--limit", type=int, help=f"newest events shown (default {LIMIT})")
        parser.add_argument("--here", action="store_true", help="this machine only")
        parser.add_argument(
            "--rebuild-index", action="store_true", help="index this machine's journal again"
        )

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        if args.rebuild_index:
            try:
                # beside --json the note goes to stderr, so that stdout stays one object
                print(_rebuild(), file=sys.stderr if args.json else out)
            except Refused as error:
                if error.code != "busy":
                    raise
                text = "the index is being written; try again"
                output.error_line(sys.stderr, text, "busy", as_json=args.json)
                return output.EXIT_ERROR
            if all(getattr(args, name) in (None, False) for name in _ASKS):
                return output.EXIT_OK
        return _show(args, out)


def _rebuild() -> str:
    query = importlib.import_module("agentctl_core.timeline.query")
    journal = records.context().paths.journal_dir
    index = query.open_index()
    try:
        rows = index.rebuild(journal, query.derive_ctx(), wait=BUDGET_S)
    finally:
        index.close()
    return f"index rebuilt: {rows} events from {len(Journal(journal).days())} days"


def _show(args: argparse.Namespace, out: TextIO) -> int:
    try:
        scope = groupmap.scope_of(args.target, args.group, args.host)
    except NotFound as error:
        raise Refused("bad_request", str(error)) from None
    end = records.context().clock.now()
    if args.until is not None and not (end := parse(args.until)):
        raise Refused("bad_request", f"--until is an ISO-8601 time: {args.until[:40]!r}")
    start = end - groupmap.since_seconds(args.since or "24h", SINCE_MAX_S)
    limit = LIMIT if args.limit is None else args.limit
    if not 1 <= limit <= remote.LIMIT_MAX:
        raise Refused("bad_request", f"--limit is 1 to {remote.LIMIT_MAX}")
    kinds = [kind for kind in (args.kinds or "").split(",") if kind]
    shown = False

    def progress(done: int, known: int) -> None:
        nonlocal shown
        shown = True
        print(f"\rindexing the journal: {done}/{known} lines", end="", file=sys.stderr, flush=True)

    try:
        page = remote.page(
            scope,
            (iso(start), iso(end)),
            kinds or None,
            limit,
            budget_s=BUDGET_S,
            progress=progress,
            here=args.here,
        )
    finally:
        if shown:
            print(file=sys.stderr)
    if args.json:
        data = {"events": page.events, "more": page.more, "cursor": page.cursor}
        output.emit_json(out, data | {"stale": page.stale})
        return output.EXIT_OK
    for event in reversed(page.events):
        print(line(event), file=out)
    if page.stale:
        print(f"stale: {', '.join(output.clean(host) for host in page.stale)}", file=out)
    return output.EXIT_OK
