"""Secret redaction for everything that is written to a journal, a log or shown from a transcript.

Best effort and pattern based: `text` replaces what looks like a secret with `‹redacted:<kind>›`,
`path_hidden` says whether a file's contents must not be shown at all.
"""

from __future__ import annotations

import fnmatch
import itertools
import logging
import os
import posixpath
import re
from typing import Any

HIDDEN = "‹file contents hidden›"
ENV_EXTRA = "ORBERAD_REDACT_EXTRA"

_log = logging.getLogger("orberad.redact")

# A key or token only counts at the start of a word: "task-<long words>" is not an "sk-" key.
_START = r"(?<![A-Za-z0-9])"

# Specific token shapes first, the generic `name = value` rule last (see _PAIR).
_TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?"
            r"(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[^\n]*|\Z)",
            re.S,
        ),
    ),
    ("anthropic", re.compile(_START + r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai", re.compile(_START + r"sk-(?:proj-)?[A-Za-z0-9_-]{20,}")),
    ("github", re.compile(_START + r"gh[pousr]_[A-Za-z0-9]{30,}")),
    ("github", re.compile(_START + r"github_pat_[A-Za-z0-9_]{40,}")),
    ("aws", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("slack", re.compile(_START + r"xox[abposr]-[A-Za-z0-9-]{10,}")),
    ("telegram", re.compile(_START + r"\d{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")),
    ("gitlab", re.compile(_START + r"glpat-[A-Za-z0-9_-]{20,}(?:\.[A-Za-z0-9_-]+)*")),
    ("google", re.compile(_START + r"AIza[A-Za-z0-9_-]{30,}")),
    ("npm", re.compile(_START + r"npm_[A-Za-z0-9]{30,}")),
)
# Tried once per run of word characters, at the first "eyJ" that starts a word: trying every
# "eyJ" of a run would take quadratic time.
_JWT = re.compile(
    r"(?<![\w-])(?P<before>(?>[\w-]*?" + _START + r"(?=eyJ)))"
    r"[\w-]{13,}+\.[\w-]{10,}+\.[\w-]{10,}"
)
_AUTHORIZATION = re.compile(r"""(?i)(authorization["']?\s*:\s*["']?(bearer|basic)\s+)[^\s"']+""")
_URL = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
# The user part of an http(s) address is a credential even without a password (a token).
_URL_TOKEN = re.compile(r"(?i)\b(https?)://[^/\s:@]+@")
_PAIR = re.compile(
    r"(?i)" + _START + r"(?P<key>(?:password|passwd|secret|token|api[_-]?key)"
    r"""(?P<suffix>(?:[_-][A-Za-z0-9]+){0,4})["']?\s*[:=]\s*)"""
    r"""(?P<value>"[^"\n]*"|'[^'\n]*'|\S+)"""
)
# Values that are a reference or a placeholder, not a secret.
_NOT_SECRET = re.compile(r"‹redacted|\$\{?[A-Za-z_]\w*\}?$|(?:none|null|true|false)$", re.I)

_HIDDEN_NAMES = (
    ".env*",
    "*.pem",
    "*.key",
    "id_*",
    "*secret*",
    "*credential*",
    "*.age",
    "secrets.nix",
)

# (path, mtime) -> compiled patterns; one entry
_extra_cache: dict[tuple[str, int], tuple[re.Pattern[str], ...]] = {}


def _extra_rules() -> tuple[re.Pattern[str], ...]:
    """The patterns of the file named by ORBERAD_REDACT_EXTRA, reread only when it changes."""
    path = os.environ.get(ENV_EXTRA)
    if not path:
        return ()
    try:
        stamp = (path, os.stat(path).st_mtime_ns)
        if stamp in _extra_cache:
            return _extra_cache[stamp]
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return ()
    rules = []
    bad = []
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            rules.append(re.compile(line))
        except re.error:
            bad.append(number)
    # Cache before warning: the warning itself passes through this function when it is logged.
    compiled = tuple(rules)
    _extra_cache.clear()
    _extra_cache[stamp] = compiled
    for number in bad:
        _log.warning("%s line %d is not a valid pattern, skipped", path, number)
    return compiled


def _pair(match: re.Match[str]) -> str:
    value = match["value"]
    quote = value[0] if value[0] in "\"'" else ""
    inner = value[1:-1] if quote else value
    # "token_count: 5" is a number about tokens, not a token.
    if not inner or _NOT_SECRET.match(inner) or (match["suffix"] and len(inner) < 3):
        return match[0]
    return f"{match['key']}{quote}‹redacted:secret›{quote}"


def text(s: str) -> str:
    """Every match becomes `‹redacted:<kind>›`; None becomes ""."""
    if s is None:
        return ""
    s = str(s)
    for kind, pattern in _TOKENS:
        s = pattern.sub(f"‹redacted:{kind}›", s)
    s = _JWT.sub(r"\g<before>‹redacted:jwt›", s)
    s = _AUTHORIZATION.sub(lambda m: f"{m[1]}‹redacted:{m[2].lower()}›", s)
    s = _URL.sub("://‹redacted:url_credentials›@", s)
    s = _URL_TOKEN.sub(r"\1://‹redacted:url_credentials›@", s)
    s = _PAIR.sub(_pair, s)
    for pattern in _extra_rules():
        s = pattern.sub("‹redacted:extra›", s)
    return s


def value(obj: Any) -> Any:
    """`text` over every string inside dicts, lists and tuples; keys and other values are kept."""
    if isinstance(obj, str):
        return text(obj)
    if isinstance(obj, dict):
        return {key: value(item) for key, item in obj.items()}
    if isinstance(obj, list):
        return [value(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(value(item) for item in obj)
    return obj


def path_hidden(path: str) -> bool:
    """True when the contents of this file must be replaced by HIDDEN."""
    if not path:
        return False
    normal = posixpath.normpath(str(path).strip().strip("\"'"))
    parts = [part.lower() for part in normal.split("/") if part]
    if not parts:
        return False
    if any(fnmatch.fnmatchcase(parts[-1], glob) for glob in _HIDDEN_NAMES):
        return True
    parents = parts[:-1]
    if ".ssh" in parents:
        return True
    return (".config", "sops") in itertools.pairwise(parents)
