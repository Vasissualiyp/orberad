"""`actl model` switches an agent's model; `actl models` lists them."""

from __future__ import annotations

import argparse
from typing import TextIO

from agentctl_core import agents
from agentctl_core.agents import rails
from agentctl_core.cli import fields
from agentctl_core.cli.fields import REF, opt
from agentctl_core.hosts import route


def _switch(args: argparse.Namespace, out: TextIO) -> int:
    rec = route.set_model(args.ref, args.model, actor=rails.cli_actor())
    return fields.emit_card(args, out, rec, "switched")


def _list(args: argparse.Namespace, out: TextIO) -> int:
    kind = args.kind or args.booted.config.get("agents.default_kind", "claude")
    found = agents.model_catalogue(kind, fresh=args.fresh)
    lines = [
        "  ".join(filter(None, (m.id, m.label, m.default and "default", m.denied and "denied")))
        for m in found
    ]
    return fields.emit(args, out, {"models": found}, lines)


Model = fields.Command(_switch, REF, opt("model", metavar="MODEL"))
Models = fields.Command(
    _list,
    opt("-k", "--kind", help="harness (default: [agents] default_kind)"),
    opt("--fresh", action="store_true", help="do not use the cached list"),
)
