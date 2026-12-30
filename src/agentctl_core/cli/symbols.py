"""`actl symbols`: what the state words and their signs mean."""

from __future__ import annotations

import argparse
from typing import TextIO

from agentctl_core.cli import fields
from agentctl_core.model.types import WORDS

# word -> (glyph, meaning)
SYMBOLS = {
    "working": ("▶", "busy with a turn"),
    "waiting_input": ("?", "asks you a question"),
    "needs_permission": ("!", "waits for you to allow something"),
    "done": ("✓", "finished its turn; not looked at yet"),
    "idle": ("○", "ready for the next message"),
    "error": ("✗", "stopped on an error"),
    "limited": ("‖", "stopped at a usage limit"),
    "dead": ("†", "the process has ended"),
    "background": ("◐", "finished its turn; background work still runs"),
}


def _run(args: argparse.Namespace, out: TextIO) -> int:
    rows = [{"state": w, "glyph": SYMBOLS[w][0], "meaning": SYMBOLS[w][1]} for w in WORDS]
    lines = [f"{row['glyph']}  {row['state']:<17} {row['meaning']}" for row in rows]
    return fields.emit(args, out, {"symbols": rows}, lines)


Command = fields.Command(_run)
