"""Showing a notice on a terminal and asking the person: the side of the notice that meets them."""

from __future__ import annotations

import shutil
import sys
import textwrap
import unicodedata
from collections.abc import Sequence
from typing import Any

from agentctl_core.kernel.errors import Refused


def agree(shown: dict, question: str, *, yes: bool, as_json: bool, again: str = "") -> bool:
    """Show the notice and ask; --yes answers yes. `again` is the command that installs what
    this notice shows and nothing else (with --expect), for the answer without a terminal."""
    asking = not yes and sys.stdin.isatty()
    # With --json the notice is in the answer or in the error, and stderr is kept for that.
    if not as_json or asking:
        show(shown["lines"], sys.stderr)
    if yes:
        return True
    if not asking:
        if not again:
            why = "not a terminal, so nothing can be asked: use --yes"
            raise Refused("confirm_required", why, notice=shown)
        why = f"not a terminal, so nothing can be asked; to install what was shown, run: {again}"
        extra = {"notice_id": shown["notice_id"], "command": again}
        raise Refused("confirm_required", why, notice=shown, **extra)
    print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def wrapped(text: Sequence[str], width: int) -> list[str]:
    """The lines cut to `width` columns, each continuation indented under the values. A terminal
    that wrapped a long value itself would start the rest at the left edge, where an author's
    text could pass for a line of its own."""
    out = []
    for line in text:
        rest, indent = line, ""
        while _columns(rest) > width - len(indent):
            cut = _fit(rest, width - len(indent))
            out.append(indent + rest[:cut])
            rest, indent = rest[cut:].lstrip(" "), " " * 10
        out.append(indent + rest)
    return out


def _columns(text: str) -> int:
    return sum(_width(c) for c in text)


def _width(c: str) -> int:
    if unicodedata.combining(c):
        return 0
    return 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1


def _fit(text: str, width: int) -> int:
    """Where to cut: the last space after the label that fits, else as many characters as fit."""
    used, last_space = 0, 0
    for at, c in enumerate(text):
        used += _width(c)
        if used > width:
            return last_space if last_space > 10 else max(at, 1)
        if c == " ":
            last_space = at
    return len(text)


def show(text: Sequence[str], stream: Any) -> None:
    """Print a notice; on a terminal, cut to its width."""
    if stream.isatty():
        text = terminal(text, max(40, shutil.get_terminal_size().columns - 1))
    print("\n".join(text), file=stream)


def terminal(text: Sequence[str], width: int) -> list[str]:
    """The lines cut to `width`; the closing warning, actl's own sentence after everything an
    author wrote, as one paragraph from the left edge."""
    from agentctl_core.plugins.notice import WARNING

    if tuple(text[-len(WARNING) :]) != WARNING:
        return wrapped(text, width)
    return wrapped(text[: -len(WARNING)], width) + textwrap.wrap(" ".join(WARNING), width)
