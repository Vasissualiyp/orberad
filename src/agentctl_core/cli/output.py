"""What commands print: JSON or short text, and errors with their exit codes."""

from __future__ import annotations

import json
import os
import secrets
import unicodedata
from typing import Any, TextIO

from agentctl_core.kernel import log
from agentctl_core.kernel.errors import (
    REFUSED_CODES,
    ActlError,
    Ambiguous,
    ConfigError,
    Conflict,
    Denied,
    NotFound,
    RateLimited,
    Refused,
)
from agentctl_core.kernel.text import strip_ansi
from agentctl_core.model.codec import to_dict

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_REFUSED = 3
EXIT_NOT_FOUND = 4
EXIT_STALE = 5
EXIT_INTERRUPTED = 130

EXIT_CODES = """exit codes:
  0  ok
  1  internal or other error
  2  usage, bad request or config
  3  refused, denied or rate limited
  4  not found or ambiguous
  5  stale or conflict
  130  interrupted"""

# Characters that reorder the text around them on screen.
_BIDI = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_PLANNED = "planned:"


def clean(text: str, *, lines: bool = False) -> str:
    """Text that someone else wrote, made safe to print: no escape sequences, control
    characters or direction overrides. Newlines and tabs stay only with `lines`."""
    kept = "\n\t" if lines else ""
    out = []
    for char in strip_ansi(text):
        if char in kept or (unicodedata.category(char) not in ("Cc", "Cs") and char not in _BIDI):
            out.append(char)
        elif char in "\n\t":
            out.append(" ")
    return "".join(out)


def width(text: str) -> int:
    """Terminal columns the text takes."""
    return sum(
        0
        if unicodedata.category(c) in ("Mn", "Me", "Cf")
        else 2
        if unicodedata.east_asian_width(c) in "WF"
        else 1
        for c in text
    )


def fit(text: str, columns: int) -> str:
    """The text cut to at most `columns` terminal columns, with an ellipsis when cut."""
    if width(text) <= columns:
        return text
    while text and width(text) > max(columns - 1, 0):
        text = text[:-1]
    return text + "…"


def pad(text: str, columns: int) -> str:
    return text + " " * max(columns - width(text), 0)


def colours(out: TextIO) -> bool:
    return out.isatty() and not os.environ.get("NO_COLOR")


def emit_json(out: TextIO, data: Any) -> None:
    """One JSON object on one line; dataclasses go through the codec."""
    print(json.dumps(to_dict(data), separators=(",", ":")), file=out)


def classify(error: BaseException) -> tuple[str, int]:
    """(code, exit status) of an error; "internal" for one the program does not raise."""
    if isinstance(error, Denied):  # its own code is for the audit log only
        return "denied", EXIT_REFUSED
    if isinstance(error, ActlError) and error.code == "manifest":  # a bad plugin.toml or id
        return error.code, EXIT_USAGE
    if isinstance(error, Refused):
        return error.code, REFUSED_CODES.get(error.code, (403, EXIT_REFUSED))[1]
    for kind, status in (
        (NotFound, EXIT_NOT_FOUND),
        (Conflict, EXIT_STALE),
        (RateLimited, EXIT_REFUSED),
        (ConfigError, EXIT_USAGE),
        (ActlError, EXIT_ERROR),
    ):
        if isinstance(error, kind):
            return error.code, status
    if isinstance(error, NotImplementedError) and str(error).startswith(_PLANNED):
        return "planned", EXIT_REFUSED
    if isinstance(error, TimeoutError):
        return "timeout", EXIT_ERROR
    return "internal", EXIT_ERROR


def error_line(err: TextIO, message: str, code: str, *, as_json: bool, **extra: Any) -> None:
    if as_json:
        body = {**extra, "error": message, "code": code}
        print(json.dumps(body, default=str, separators=(",", ":")), file=err)
    else:
        print(f"actl: {clean(message)}", file=err)


def report(err: TextIO, error: BaseException, *, as_json: bool) -> int:
    """Print one error and return its exit status."""
    code, status = classify(error)
    if code == "internal":
        return _internal(err, error, as_json=as_json)
    extra: dict[str, Any] = {}
    if isinstance(error, Refused):
        extra = dict(error.extra)
    elif isinstance(error, Ambiguous):
        extra = {"candidates": list(error.candidates)}
    elif isinstance(error, Conflict):
        extra = {"current": error.current}
    elif isinstance(error, RateLimited):
        extra = {"retry_after": error.retry_after}
    message = str(error) or code
    error_line(err, message, code, as_json=as_json, **extra)
    return status


def _internal(err: TextIO, error: BaseException, *, as_json: bool) -> int:
    ident = secrets.token_hex(4)
    logger = log.get("cli")
    # With --json stderr holds one object, so the traceback waits for ACTL_LOG=debug.
    show = logger.debug if as_json else logger.error
    show("internal error %s", ident, exc_info=(type(error), error, error.__traceback__))
    message = f"internal error ({ident}); see the log"
    error_line(err, message, "internal", as_json=as_json, id=ident)
    return EXIT_ERROR
