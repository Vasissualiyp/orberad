"""The shape of a saved workspace: a binary tiling tree with panels at its leaves.

{"type": "split", "dir": "h"|"v", "ratio": 0.5, "a": node, "b": node}
{"type": "panel", "id": "p-...", "panel": "<panel type>", "state": {...}}

The empty workspace is {}. A node may carry "x", which is kept."""

from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Callable, Mapping
from typing import Any

from agentctl_core.kernel.errors import bad_request as _bad

LIMITS = {"workspaces": 30, "panels": 12, "bytes": 65536, "depth": 8, "state_bytes": 16384}
ID_RE = r"[A-Za-z0-9_.-]{1,64}"
PANEL_ID_RE = r"p-[a-z0-9]{6,12}"
TYPE_RE = r"[a-z][a-z0-9_.-]{0,63}"
RESERVED = ("order", "delete")
RATIO_MIN = 0.05

Checks = Mapping[str, Callable[[dict], dict]]


def _bytes(value: Any) -> int:
    """The length of the compact JSON; ValueError and the like for what JSON cannot hold."""
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return len(text.encode("utf-8", "backslashreplace"))


def size(name: str, root: Mapping[str, Any]) -> int:
    try:
        return _bytes({"name": name, "root": root})
    except (ValueError, TypeError, RecursionError):
        raise _bad("not a node") from None


def _ratio(value: Any) -> float:
    finite = isinstance(value, (int, float)) and not isinstance(value, bool)
    if not finite or (isinstance(value, float) and not math.isfinite(value)):
        raise _bad("bad split")
    return value


def _state(ident: str, kind: str, state: Any, checks: Checks) -> dict:
    if not isinstance(state, dict):
        raise _bad("bad panel")
    try:
        if _bytes(state) > LIMITS["state_bytes"]:
            raise _bad("state too large")
        if kind in checks:
            state = checks[kind](copy.deepcopy(state))
            if not isinstance(state, dict):
                raise _bad("bad panel")
            if _bytes(state) > LIMITS["state_bytes"]:
                raise _bad("state too large")
    except ValueError as error:  # from the check of the type, or not a JSON value
        raise _bad(f"panel {ident}: {error}") from None
    except (TypeError, RecursionError):
        raise _bad("bad panel") from None
    return state


def _walk(node: Any, depth: int, checks: Checks, seen: set[str]) -> dict:
    if not isinstance(node, dict) or node.get("type") not in ("split", "panel"):
        raise _bad("not a node")
    if depth > LIMITS["depth"]:
        raise _bad("too deep")
    if node["type"] == "split":
        if node.get("dir") not in ("h", "v") or "a" not in node or "b" not in node:
            raise _bad("bad split")
        out = {"type": "split", "dir": node["dir"], "ratio": _ratio(node.get("ratio"))}
        out["a"] = _walk(node["a"], depth + 1, checks, seen)
        out["b"] = _walk(node["b"], depth + 1, checks, seen)
    else:
        ident, kind = node.get("id"), node.get("panel")
        if not (isinstance(ident, str) and re.fullmatch(PANEL_ID_RE, ident)):
            raise _bad("bad panel")
        if not (isinstance(kind, str) and re.fullmatch(TYPE_RE, kind)):
            raise _bad("bad panel")
        if ident in seen:
            raise _bad("duplicate panel id")
        seen.add(ident)
        if len(seen) > LIMITS["panels"]:
            raise _bad("too many panels")
        state = _state(ident, kind, node.get("state"), checks)
        out = {"type": "panel", "id": ident, "panel": kind, "state": state}
    if "x" in node:
        out["x"] = node["x"]
    return out


def check(root: Any, checks: Checks | None = None) -> dict:
    """The normalised tree; Refused("bad_request") naming the first problem."""
    if isinstance(root, dict) and not root:
        return {}
    return normalise(_walk(root, 0, checks or {}, set()))


def normalise(root: Mapping[str, Any]) -> dict:
    """Ratios rounded and in range, one follow chat at most, only the known keys and "x"."""
    following = False

    def visit(node: Mapping[str, Any]) -> dict:
        nonlocal following
        if node["type"] == "split":
            ratio = min(1 - RATIO_MIN, max(RATIO_MIN, round(node["ratio"], 4)))
            out = {"type": "split", "dir": node["dir"], "ratio": ratio}
            out["a"] = visit(node["a"])
            out["b"] = visit(node["b"])
        else:
            state = node["state"]
            if node["panel"] == "chat" and state.get("mode") == "follow":
                if following:
                    state = {k: v for k, v in state.items() if k != "mode"}
                following = True
            out = {"type": "panel", "id": node["id"], "panel": node["panel"], "state": state}
        if "x" in node:
            out["x"] = node["x"]
        return out

    return visit(root) if root else {}


def count(root: Any, depth: int = 0) -> int:
    """How many panels a tree names, whatever it is; for the audit log."""
    if not isinstance(root, Mapping) or depth > LIMITS["depth"]:
        return 0
    if root.get("type") == "panel":
        return 1
    return count(root.get("a"), depth + 1) + count(root.get("b"), depth + 1)
