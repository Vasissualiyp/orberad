"""Checks of the arguments of a group operation. Nothing here changes anything."""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Mapping
from typing import Any

from agentctl_core.kernel.errors import bad_request as bad

NAME_MAX = 60
LONG_MAX = 500
RULE_TYPES = ("git_common", "cwd_prefix", "project")


def take(args: Mapping[str, Any], what: str, required: str = "", optional: str = "") -> None:
    """Refuse a missing argument and one the operation does not know."""
    need, may = set(required.split()), set(optional.split())
    if missing := need - set(args):
        raise bad(f"{what} needs {', '.join(sorted(missing))}")
    if unknown := set(args) - need - may:
        raise bad(f"{what} does not take {', '.join(sorted(map(str, unknown))[:5])}")


def name_of(value: Any, what: str) -> str:
    name = " ".join(value.split()) if isinstance(value, str) else ""
    if not name or len(name) > NAME_MAX:
        raise bad(f"{what} must be a text of 1 to {NAME_MAX} characters")
    return name


def flag(args: Mapping[str, Any], name: str, default: bool = False) -> bool:
    value = args.get(name, default)
    if not isinstance(value, bool):
        raise bad(f"{name} must be true or false")
    return value


def colour_of(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 255:
        raise bad("colour must be 0 to 255")
    return value


def description_of(value: Any) -> str:
    if value is not None and not (isinstance(value, str) and len(value) <= LONG_MAX):
        raise bad(f"description must be a text of at most {LONG_MAX} characters, or nothing")
    return value or ""


def id_list(value: Any, name: str, limit: int) -> list[str]:
    """A list of 1 to `limit` texts, each kept once."""
    if not (isinstance(value, (list, tuple)) and 0 < len(value) <= limit) or not all(
        isinstance(v, str) and v for v in value
    ):
        raise bad(f"{name} must be a list of 1 to {limit} ids")
    return list(dict.fromkeys(value))


def rule_of(value: Any, rule_types: Collection[str] = RULE_TYPES) -> dict[str, Any]:
    """The stored form of one grouping rule."""
    ok = isinstance(value, Mapping) and set(value) <= {"type", "value", "host"}
    kind = value.get("type") if ok else None
    text = value.get("value") if ok else None
    host = (value.get("host") or "*") if ok else None
    if not (
        isinstance(kind, str)
        and kind in rule_types
        and isinstance(text, str)
        and 0 < len(text.strip()) <= 400
        and isinstance(host, str)
        and len(host) <= 80
    ):
        raise bad(f"a rule is {{type: {'|'.join(rule_types)}, value, host?}}")
    text = text.strip()
    if kind in ("git_common", "cwd_prefix"):
        text = text.rstrip("/") or "/"
    return {"type": kind, "host": host, "value": text}


def same_rule(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return (a["type"], a["value"], a["host"].lower()) == (b["type"], b["value"], b["host"].lower())


def keywords_of(value: Any, limit: int) -> tuple[str, ...]:
    if not (isinstance(value, (list, tuple)) and len(value) <= limit) or not all(
        isinstance(w, str) and 0 < len(w.strip()) <= 40 for w in value
    ):
        raise bad(f"keywords must be at most {limit} words of 40 characters")
    return tuple(dict.fromkeys(w.strip() for w in value))


def _coordinate(value: Any, low: float, high: float) -> float:
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    # The range check comes first: it also refuses NaN, and integers too large for a float.
    if not (number and low <= value <= high and math.isfinite(value)):
        raise bad(f"a layout number must lie between {low:g} and {high:g}")
    return round(float(value), 1)


def place_of(
    value: Any, far: float, radius: tuple[float, float]
) -> tuple[float, float, float | None]:
    """x, y and the radius, if any, of a layout entry."""
    if not isinstance(value, Mapping):
        raise bad("a layout entry is null or {x, y, r?}")
    x = _coordinate(value.get("x"), -far, far)
    y = _coordinate(value.get("y"), -far, far)
    r = value.get("r")
    return x, y, None if r is None else float(round(_coordinate(r, *radius)))


_HOME = re.compile(r"^(/home/[^/]+|/Users/[^/]+|/root)(?=/|$)")


def remembered(rules: tuple[Any, ...], records: Any) -> tuple[Any, ...]:
    """`rules` plus one rule per agent: its repository when known, else its directory."""
    out = list(rules)
    for rec in records:
        common = rec.extra.get("git_common")
        if isinstance(common, str) and common:
            wanted = {"type": "git_common", "host": rec.host, "value": common}
        elif rec.cwd:
            # "~" stands for the home of whichever machine the rule is matched on.
            wanted = {"type": "cwd_prefix", "host": rec.host, "value": _HOME.sub("~", rec.cwd)}
        else:
            continue
        rule = rule_of(wanted)
        if not any(same_rule(rule, r) for r in out):
            out.append(rule)
    return tuple(out)
