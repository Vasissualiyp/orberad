"""`actl search` (the agents' conversations), `grep` and `recent` (past sessions)."""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from typing import TextIO

from agentctl_core import agents
from agentctl_core.cli import fields
from agentctl_core.cli.fields import opt
from agentctl_core.model import ids

KIND = opt("-k", "--kind", help="only this harness")


def _lines(rows: Iterable[tuple], partial: bool = False) -> list[str]:
    lines = ["  ".join(str(cell) for cell in row if cell) for row in rows] or ["nothing found"]
    return [*lines, "(not everything was searched or listed)"] if partial else lines


def _search(args: argparse.Namespace, out: TextIO) -> int:
    refs = None
    if args.kind:
        every = agents.list_agents()
        refs = [ids.ref(r.host, r.key) for r in every if r.kind == args.kind]
    found = agents.search(" ".join(args.query), refs=refs, limit=args.n)
    rows = ((h.ref, h.turn, h.snippet) for h in found.hits)
    return fields.emit(args, out, found, _lines(rows, found.partial))


def _grep(args: argparse.Namespace, out: TextIO) -> int:
    hits = agents.grep(args.pattern, days=args.days, kind=args.kind, limit=args.n, regex=args.regex)
    keys = ("kind", "session_id", "ts", "role", "snippet")
    rows = (tuple(hit.get(key) for key in keys) for hit in hits)
    return fields.emit(args, out, {"hits": hits}, _lines(rows))


def _recent(args: argparse.Namespace, out: TextIO) -> int:
    found = agents.sessions(kind=args.kind, limit=args.n)
    rows = (
        (s.kind, s.session_id, s.ts, s.cwd, s.title, s.ref and f"open: {s.ref}")
        for s in found.sessions
    )
    return fields.emit(args, out, found, _lines(rows, found.partial))


Search = fields.Command(
    _search, opt("query", nargs="+", metavar="QUERY"), KIND, opt("-n", type=int, default=50)
)
Grep = fields.Command(
    _grep,
    opt("pattern", metavar="PATTERN"),
    opt("--regex", action="store_true"),
    opt("--days", type=int, default=30, help="how far back"),
    KIND,
    opt("-n", type=int, default=200),
)
Recent = fields.Command(_recent, KIND, opt("-n", type=int, default=50))
