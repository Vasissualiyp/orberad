"""`actl answer`: answer the permission prompt or question an agent waits on."""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Iterator
from typing import Any, TextIO

from agentctl_core.agents import rails, watch
from agentctl_core.cli import fields
from agentctl_core.cli.fields import REF, opt
from agentctl_core.hosts import route
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Agent, Answer, Option


def _run(args: argparse.Namespace, out: TextIO) -> int:
    actor = rails.cli_actor()
    rec = route.resolve(args.ref)
    missing = rec.state == "needs_permission" and not (rec.permission and rec.permission.options)
    if missing and route.elsewhere(rec.host) is None:
        watch.sweep()  # no server may be running to read the options off the screen
        rec = route.resolve(f"{rec.host}/{rec.key}", max_age=0)
    since = args.expect_since or rec.state_since
    rails.check(actor, "answer", rec, since)
    if args.expect_since is None and not args.json:
        fields.emit(args, out, None, _shown(rec))
    if args.choice or args.part or args.text:
        answer = Answer(args.choice, args.label or "", _parts(args.part, args.text))
    else:
        answer = _ask(rec)
    rec = route.answer(f"{rec.host}/{rec.key}", answer, actor=actor, expect_since=since)
    return fields.emit_card(args, out, rec, "answered", answered=True)


def _parts(chosen: list[str], typed: list[str]) -> tuple[dict[str, Any], ...]:
    parts: dict[str, dict[str, Any]] = {}
    for item, text in [(i, False) for i in chosen] + [(i, True) for i in typed]:
        key, equals, value = item.partition("=")
        if not equals or not key:
            raise Refused("bad_request", f"expected KEY=VALUE, not {item!r}")
        part = parts.setdefault(key, {"key": key, "values": []})
        if text:
            part["text"] = value
        else:
            part["values"].append(value)
    return tuple(parts.values())


def _shown(rec: Agent) -> Iterator[str]:
    if rec.permission:
        yield rec.permission.text
        yield from _options(rec.permission.options)
    for part in rec.question.parts if rec.question else ():
        yield f"{part.key}: {part.text}"
        yield from _options(part.options)


def _options(options: Iterable[Option]) -> Iterator[str]:
    for o in options:
        yield f"  {o.n}. {o.label}"
        yield from [f"     {o.description}"] if o.description else []


def _ask(rec: Agent) -> Answer:
    if rec.state == "needs_permission":
        options = rec.permission.options if rec.permission else ()
        if not options:
            raise Refused("bad_request", "the options are not known: give --choice and --label")
        number = fields.ask("option number: ")
        label = next((o.label for o in options if str(o.n) == number), None)
        if label is None:
            raise Refused("bad_request", "no such option")
        return Answer(choice=number, label=label)
    if rec.state != "waiting_input" or not rec.question:
        raise Refused("stale", "the agent is not asking anything")
    parts = []
    for part in rec.question.parts:
        typed = fields.ask(f"{part.key} (option numbers or text): ")
        labels = {str(o.n): o.label for o in part.options}
        words = [word.strip() for word in typed.split(",")]
        if all(word in labels for word in words):
            parts.append({"key": part.key, "values": [labels[word] for word in words]})
        elif typed:
            parts.append({"key": part.key, "text": typed})
    return Answer(parts=tuple(parts))


Command = fields.Command(
    _run,
    REF,
    opt("--choice", metavar="N", help="number of a permission option"),
    opt("--label", help="its text, exactly as shown"),
    opt("--part", action="append", default=[], metavar="KEY=VALUE", help="choose an option"),
    opt("--text", action="append", default=[], metavar="KEY=TEXT", help="type an answer"),
    opt("--expect-since", metavar="TS", help="refuse if the state changed"),
)
