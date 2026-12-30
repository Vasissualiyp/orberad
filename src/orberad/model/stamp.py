"""The line in front of a message an agent sent: who sent it and how many hops it has made.

A person can type the same line, so it only says who a message names as its sender: pages show it
in words, and nothing trusts it beyond the hop count (agents.stamp).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import NamedTuple

STAMP = "[orberad-message from={ref} hop={hop}/3]"
STAMP_RE = re.compile(r"^\[orberad-message from=(\S{1,140}) hop=([0-9])/3\]")
UNKNOWN = "unknown"


class Stamp(NamedTuple):
    sender: str | None  # None for "unknown"
    hop: int
    text: str  # what follows the line


def parse(text: str) -> Stamp | None:
    """The stamp at the very start of `text`; None when it has none."""
    found = STAMP_RE.match(text or "")
    if not found:
        return None
    rest = text[found.end() :]
    sender = None if found[1] == UNKNOWN else found[1]
    return Stamp(sender, int(found[2]), rest[1:] if rest.startswith("\n") else rest)


def text_of(text: str) -> str:
    """`text` without its stamp."""
    found = parse(text)
    return found.text if found else text


def senders(texts: Iterable[str]) -> Iterator[str]:
    """The agents that the stamps of `texts` name."""
    for text in texts:
        found = parse(text)
        if found and found.sender:
            yield found.sender
