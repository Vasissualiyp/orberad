"""`actl handoff` and `actl duplicate`: a new agent from an old one."""

from __future__ import annotations

import argparse
import os
from typing import TextIO

from agentctl_core.agents import rails
from agentctl_core.cli import fields
from agentctl_core.cli.fields import REF, opt
from agentctl_core.groups import lineage
from agentctl_core.hosts import route
from agentctl_core.kernel.paths import expand_user
from agentctl_core.model.types import DuplicateSpec, HandoffPreview, HandoffSpec


def _dir(path: str | None) -> str | None:
    return os.path.abspath(expand_user(path)) if path else None


def _handoff(args: argparse.Namespace, out: TextIO) -> int:
    spec = HandoffSpec(
        kind=args.to,
        model=args.model,
        cwd=_dir(args.dir),
        note=args.note,
        transcript=not args.no_transcript,
        close_source=args.close,
        mark_old=args.mark_old,
        expect_since=args.expect_since,
    )
    actor = rails.cli_actor()
    if args.dry_run:
        preview = route.handoff_preview(args.ref, spec, actor=actor)
        return fields.emit(args, out, preview, _lines(preview))
    rec = lineage.handoff(args.ref, spec, actor=actor)
    return fields.emit_card(args, out, rec, "handed off to")


def _lines(preview: HandoffPreview) -> list[str]:
    chosen = ", ".join(f"{k}={v}" for k, v in preview.defaults.items() if v)
    size = preview.transcript
    return [
        f"from {preview.source}: {chosen}",
        f"transcript: {size.turns} turns, {size.bytes} bytes, {size.dropped} dropped",
        *(f"warning: {warning}" for warning in preview.warnings),
        "",
        preview.brief,
    ]


def _duplicate(args: argparse.Namespace, out: TextIO) -> int:
    spec = DuplicateSpec(args.prompt, args.model, args.name, cwd=_dir(args.dir))
    rec = lineage.duplicate(args.ref, spec, actor=rails.cli_actor())
    return fields.emit_card(args, out, rec, "started")


Handoff = fields.Command(
    _handoff,
    REF,
    opt("--to", metavar="KIND", help="harness of the new agent"),
    opt("--model"),
    opt("-C", "--dir", help="working directory of the new agent"),
    opt("--note", default="", help="an extra instruction for it"),
    opt("--no-transcript", action="store_true", help="the brief alone"),
    opt("--close", action="store_true", help="stop the old agent afterwards"),
    opt("--mark-old", choices=("done", "idle")),
    opt("--dry-run", action="store_true", help="show what it would do"),
    opt("--expect-since", metavar="TS", help="refuse if the state changed"),
)
Duplicate = fields.Command(
    _duplicate,
    REF,
    opt("prompt", nargs="?", metavar="PROMPT", help="its first message"),
    opt("--model"),
    opt("--name"),
    opt("-C", "--dir", help="working directory"),
)
