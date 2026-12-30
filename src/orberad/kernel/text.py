"""Small helpers for text that goes into records, cards and file names."""

from __future__ import annotations

import ast
import json
import re
import unicodedata
from typing import Any

_ANSI = re.compile(
    r"\x1b(?:"
    r"[\]P_^X][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC, DCS and other strings
    r"|\[[0-?]*[ -/]*[@-~]"  # CSI
    r"|[ -/]+[0-~]"  # charset selection and the like
    r"|[0-~]"  # any other two-character sequence
    r")"
)
_SPECIAL = re.compile(r"[^ -~\n\t]")
# printable to Python, and drawn as nothing: fillers and variation selectors
_UNSEEN = frozenset(
    map(
        chr,
        (
            *(0x34F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0),
            *range(0x180B, 0x1810),
            *range(0xFE00, 0xFE10),
            *range(0xE0100, 0xE01F0),
        ),
    )
)
_MESSAGE_KEYS = ("message", "title", "text", "error", "name", "type")
_NAME_KEEP = frozenset("._-+()[]@,=~#")
_NAME_BYTES = 255
_EXT_MAX = 16
_DEFAULT_NAME = "file"


def cap(s: Any, n: int) -> tuple[str, bool]:
    """(the first n characters, whether anything was cut); None is ""."""
    s = "" if s is None else str(s)
    n = max(n, 0)
    return s[:n], len(s) > n


def one_line(s: Any, n: int) -> str:
    """Whitespace (newlines included) collapsed to single spaces, then capped."""
    return cap(" ".join(("" if s is None else str(s)).split()), n)[0]


def plain(value: Any) -> str:
    """Display text for a field that may hold structured data: its message when there is one.

    Some harnesses report errors as objects, or as the JSON or repr of one.
    """
    try:
        return _plain(value, 0)
    except RecursionError:
        return str(type(value).__name__)


def _plain(value: Any, depth: int) -> str:
    if depth > 8:
        return "…"
    if isinstance(value, str):
        parsed = _parse(value)
        return value if parsed is None else _plain(parsed, depth + 1)
    if isinstance(value, dict):
        for key in _MESSAGE_KEYS:
            if value.get(key):
                return _plain(value[key], depth + 1)
        return " ".join(f"{k}={_plain(v, depth + 1)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return "; ".join(filter(None, (_plain(v, depth + 1) for v in value)))
    return "" if value is None else str(value)


def _parse(s: str) -> dict[Any, Any] | list[Any] | None:
    s = s.strip()
    if s[:1] not in ("{", "["):
        return None
    for load in (json.loads, ast.literal_eval):
        try:
            value = load(s)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            continue
        return value if isinstance(value, (dict, list)) else None
    return None


def strip_ansi(s: str) -> str:
    """Terminal escape sequences removed."""
    return _ANSI.sub("", s)


def visible(s: str) -> str:
    """Every character but newline and tab that shows as nothing, as a space or by moving others,
    spelled out: none is missed, and none acts on the terminal or the chat that shows the text."""
    return _SPECIAL.sub(
        lambda m: (
            m[0]
            if m[0].isprintable() and m[0] not in _UNSEEN
            else m[0].encode("unicode_escape").decode()
        ),
        s,
    )


def safe_name(s: str, n: int = 100) -> str:
    """One safe path component of at most n characters, the extension kept; "file" if empty.

    No separators, control or format characters (bidirectional overrides included), no leading
    dots, dashes or spaces.
    """
    name = unicodedata.normalize("NFC", str(s or ""))
    name = re.split(r"[\\/]", name)[-1]
    kept = []
    for char in name:
        category = unicodedata.category(char)
        if category[0] == "C" or category in ("Zl", "Zp"):
            continue
        kept.append(char if char.isalnum() or char in _NAME_KEEP else "_")
    name = re.sub(r"_{2,}", "_", "".join(kept)).lstrip("._ -").rstrip("._ ")
    if not name:
        return _DEFAULT_NAME[: max(n, 1)]
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    ext = ext[: max(0, min(_EXT_MAX, n - 2))]
    suffix = f".{ext}" if ext else ""
    stem = stem[: max(1, n - len(suffix))]
    while len(stem) > 1 and len((stem + suffix).encode()) > _NAME_BYTES:
        stem = stem[:-1]
    return (stem.rstrip("._ -") or _DEFAULT_NAME[: max(n - len(suffix), 1)]) + suffix
