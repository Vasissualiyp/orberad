"""`actl mark|unmark|seen|pin|label|name|dismiss|undismiss`: what the person notes on an agent.

Also what the other command modules share: declaring a command, its output and its questions."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Iterable
from typing import Any, TextIO

from agentctl_core.agents import rails, rates, records
from agentctl_core.cli import output
from agentctl_core.hosts import route
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import MARK_STATES, Agent


def opt(*flags: str, **how: Any) -> tuple:
    return flags, how


REF = opt("ref", metavar="REF", help="host/key, key, short id or name")


class Command:
    """A target of `core.cli`: its arguments and what runs it."""

    def __init__(self, run: Callable[[argparse.Namespace, TextIO], int], *options: tuple) -> None:
        self.run, self.options = run, options

    def configure(self, parser: argparse.ArgumentParser) -> None:
        for flags, how in self.options:
            parser.add_argument(*flags, **how)


def emit(args: argparse.Namespace, out: TextIO, data: Any, lines: Iterable[str] = ()) -> int:
    """`data` with --json, else the lines made safe to print."""
    if args.json:
        output.emit_json(out, data)
    else:
        for line in lines:
            print(output.clean(line, lines=True), file=out)
    return output.EXIT_OK


def emit_card(args: argparse.Namespace, out: TextIO, rec: Agent, verb: str, **more: Any) -> int:
    card = records.card(rec)
    line = " ".join(filter(None, (verb, card.sid, card.name)))
    return emit(args, out, {**more, "card": card}, [line])


def ask(prompt: str, hint: str = "") -> str:
    """One line typed at the terminal; the prompt goes to stderr."""
    if not sys.stdin.isatty():
        raise Refused("bad_request", f"not a terminal, so nothing can be asked{hint}")
    print(prompt, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip()


def confirm(question: str) -> bool:
    return ask(f"{question} [y/N] ", ": use --yes").lower() in ("y", "yes")


def cancelled(args: argparse.Namespace, what: str) -> int:
    output.error_line(sys.stderr, what, "cancelled", as_json=args.json)
    return output.EXIT_ERROR


def _field(verb: str, values: Callable[[argparse.Namespace], dict], *options: tuple) -> Command:
    def run(args: argparse.Namespace, out: TextIO) -> int:
        rec = route.set_user_fields(args.ref, values(args), actor=rails.cli_actor())
        undone = "un" if getattr(args, "off", False) else ""
        return emit_card(args, out, rec, undone + verb)

    return Command(run, REF, *options)


Mark = _field("marked", lambda a: {"mark": a.state}, opt("state", choices=MARK_STATES))
Unmark = _field("unmarked", lambda a: {"mark": None})
Seen = _field("seen", lambda a: {"seen_at": True})
Pin = _field("pinned", lambda a: {"pinned": not a.off}, opt("--off", action="store_true"))
Label = _field("labelled", lambda a: {"label": a.text or None}, opt("text", nargs="?"))


def _name(args: argparse.Namespace, out: TextIO) -> int:
    actor = rails.cli_actor()
    rates.take_by("rename", actor)
    rec = route.set_user_fields(args.ref, {"name": args.name or None}, actor=actor)
    if args.name:
        return emit_card(args, out, rec, "named")
    card = records.card(rec)  # a word derived from the key is shown, never stored or resolved
    return emit(args, out, {"card": card}, [f"cleared the name of {card.sid}"])


Name = Command(_name, REF, opt("name", nargs="?", help="leave out to clear the name"))
Dismiss = _field("dismissed", lambda a: {"dismissed": True})
Undismiss = _field("shown again", lambda a: {"dismissed": None})
