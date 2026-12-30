"""`actl ls`: the agents, the ones that need a person first."""

from __future__ import annotations

import argparse
import shutil
import time
from collections.abc import Sequence
from typing import TextIO

from agentctl_core import groups
from agentctl_core.cli import output
from agentctl_core.hosts import fleet, inventory
from agentctl_core.kernel.clock import parse
from agentctl_core.model.types import Card, Fleet, HostRow

HEADINGS = ("SID", "NAME", "STATE", "TITLE", "PLACE", "AGE")
TITLE = HEADINGS.index("TITLE")
PLACE_MAX = 30
TITLE_MIN = 12
FIRST_WAIT_S = 8.0
# statuses of a machine that is not asked
NOT_POLLED = ("local", "unpolled", "config", "off")
# SGR colour of a display word
COLOURS = {
    "needs_permission": "1;31",
    "waiting_input": "1;33",
    "error": "31",
    "limited": "35",
    "done": "32",
    "working": "36",
    "background": "36",
    "idle": "2",
    "dead": "2",
}


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("-a", "--all", action="store_true", help="include dead agents")
        parser.add_argument("--main", action="store_true", help="leave out subagents")
        parser.add_argument("--host", help="only the agents of this machine")
        parser.add_argument("--group", help='only the agents of this group ("-": of none)')
        parser.add_argument("--fresh", action="store_true", help="ask every machine again")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        if args.host is not None:
            inventory.get(args.host)  # a mistyped name must not read as "no agents"
        group_id = None
        if args.group is not None:
            from agentctl_core.cli import group  # it imports this module

            group_id = group.group_id(groups.view(), args.group)
        seen = fleet_view(fresh=args.fresh)
        cards = [
            card
            for card in seen.cards
            if (args.all or card.state != "dead")
            and (card.main or not args.main)
            and args.host in (None, card.host)
            # "__none" stands for the agents of no group, which hold None
            and (group_id is None or (card.group_id or "__none") == group_id)
        ]
        if args.json:
            output.emit_json(out, {"cards": cards, "hosts": seen.hosts})
            return output.EXIT_OK
        if cards:
            columns = shutil.get_terminal_size().columns if out.isatty() else None
            for line in table(cards, columns=columns, colour=output.colours(out)):
                print(line, file=out)
        else:
            print("no agents", file=out)
        for host in seen.hosts:
            if not host.up or host.stale:
                print(_trouble(host), file=out)
        return output.EXIT_OK


def wait_s() -> float:
    """How long to wait for slow machines: longer while one has never answered and never failed
    (a write elsewhere clears `polled_at`, but not the "ok" of a machine that has answered)."""
    for data in fleet.host_data(wait=0.0):
        if data.status not in (*NOT_POLLED, "ok") and data.failures == 0:
            return FIRST_WAIT_S
    return fleet.EARLY_S


def retry_down() -> None:
    """A person asked: a machine that failed a moment ago gets a real try now."""
    for conf in inventory.hosts():
        if fleet.down(conf.name) is not None:
            fleet.touch(conf.name)


def fleet_view(*, fresh: bool = False) -> Fleet:
    """The agents of every machine, each in its group and project."""
    if fresh:
        retry_down()
    max_age = 0.0 if fresh else None
    return groups.annotate(fleet.snapshot(all=True, max_age=max_age, wait=wait_s()))


def _trouble(host: HostRow) -> str:
    line = f"{host.name}: {host.x.get('status', 'down')}"
    if host.error:
        line += f" - {output.clean(host.error)}"
    if host.age_s is not None:
        line += f" (data {age_text(host.age_s)} old)"
    return line


def age_text(seconds: float) -> str:
    """A duration in one unit: "12s", "3m", "5h", "2d"."""
    seconds = max(0, int(seconds))
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def age(since: str, now: float | None = None) -> str:
    """How long ago, in one unit; "" when unknown."""
    then = parse(since)
    if not then:
        return ""
    return age_text((time.time() if now is None else now) - then)


def row(card: Card, now: float | None = None) -> tuple[str, ...]:
    """The cells of one card, safe to print."""
    title = output.clean(card.title)
    if card.sub:
        title = f"↳ {title}"
    place = output.fit(output.clean(card.place), PLACE_MAX)
    name = output.clean(card.name or "")
    since = age(card.state_since, now)
    if card.host_stale:  # in the last column, which is never cut
        since = f"{since} (stale)".lstrip()
    return (card.sid, name, card.word, title, place, since)


def table(cards: Sequence[Card], *, columns: int | None, colour: bool) -> list[str]:
    rows = [HEADINGS, *(row(card) for card in cards)]
    widths = [max(output.width(r[i]) for r in rows) for i in range(len(HEADINGS))]
    if columns is not None:  # the title gives way on a narrow terminal
        others = sum(widths) - widths[TITLE] + 2 * (len(HEADINGS) - 1)
        widths[TITLE] = min(widths[TITLE], max(columns - others, TITLE_MIN))
    lines = []
    for number, cells in enumerate(rows):
        padded = [output.pad(output.fit(c, w), w) for c, w in zip(cells, widths, strict=True)]
        if colour and number and cells[2] in COLOURS:
            padded[2] = f"\033[{COLOURS[cells[2]]}m{padded[2]}\033[0m"
        lines.append("  ".join(padded).rstrip())
    return lines


def columns(rows: Sequence[Sequence[str]]) -> list[str]:
    """Rows of safe cells, each column as wide as its widest cell."""
    widths = [max(output.width(row[i]) for row in rows) for i in range(len(rows[0]))]
    return [
        "  ".join(output.pad(cell, w) for cell, w in zip(row, widths, strict=True)).rstrip()
        for row in rows
    ]
