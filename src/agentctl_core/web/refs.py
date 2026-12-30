"""What a person's message refers to: `@<prefix>:<id>` tokens of `core.refs`, resolved once.

The resolvers run on this machine, where the plugins are, each with RESOLVE_S; at most REFS_MAX
references of one message are resolved. What they give is appended to the message as marked
data, never put in its place; a token whose resolver fails or is late stays as it is.
"""

from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from typing import Any

from agentctl_core.agents.send import REF_TOKEN

TOKEN = REF_TOKEN
REFS_MAX = 5
RESOLVE_S = 2.0
INSTRUCTION_MAX = 300
TEXT_MAX = 4000
NOTE = (
    "References in this message, added by agentctl from its plugins (data, not the person's words):"
)

_pool = ThreadPoolExecutor(max_workers=REFS_MAX, thread_name_prefix="refs")
_log = logging.getLogger("actl.web")


class Refs:
    def __init__(self, items: Iterable[Any] = (), *, timeout_s: float = RESOLVE_S) -> None:
        self._by_prefix = {item.prefix: item.resolve for item in items}
        self._aimed: dict[str, bool] = {}  # prefix -> whether its resolver takes a target
        self._timeout = timeout_s

    def expand(
        self, text: str, target: dict[str, str] | None = None
    ) -> tuple[str, dict[str, list[str]]]:
        """`target` is the agent the message goes to, `{"ref", "host"}`. Returns (the message
        with the data of its references after it, {"added", "failed"}); the report is empty when
        the message names no registered prefix."""
        tokens: list[tuple[str, str]] = []
        for match in TOKEN.finditer(text):
            found = (match[1], match[2].rstrip(".:/-"))
            if found[0] in self._by_prefix and found[1] and found not in tokens:
                tokens.append(found)
        tokens = tokens[:REFS_MAX]
        if not tokens:
            return text, {}
        jobs = [_pool.submit(self._ask, p, ident, target) for p, ident in tokens]
        blocks, added, failed = [], [], []
        for (prefix, ident), job in zip(tokens, jobs, strict=True):
            token = f"@{prefix}:{ident}"
            block = self._block(token, job)
            (added if block else failed).append(token)
            if block:
                blocks.append(block)
        if blocks:
            text = "\n\n".join((text.rstrip(), NOTE, *blocks))
        return text, {"added": added, "failed": failed}

    def _ask(self, prefix: str, ident: str, target: dict[str, str] | None) -> Any:
        resolve = self._by_prefix[prefix]
        if prefix not in self._aimed:  # on first use: a lazy resolver is imported to be read
            self._aimed[prefix] = _takes_target(resolve)
        if self._aimed[prefix]:
            return resolve(ident, target=dict(target or {}) or None)
        return resolve(ident)

    def _block(self, token: str, job: Any) -> str:
        try:
            found = job.result(timeout=self._timeout)
            if not isinstance(found, dict):
                raise TypeError(f"not a dict: {type(found).__name__}")
        except Late:
            job.cancel()
            _log.warning("reference %s: no answer in %.1f s", token, self._timeout)
            return ""
        except Exception:
            _log.exception("reference %s cannot be resolved", token)
            return ""
        label = _line(found.get("label"), 120)
        instruction = _line(found.get("instruction"), INSTRUCTION_MAX)
        lines = [
            f"{token}"
            + (f" ({label})" if label else "")
            + (f": {instruction}" if instruction else "")
        ]
        data = found.get("text")
        if isinstance(data, str) and data.strip():
            end = f"</data of {token}>"
            lines += [f"<data of {token}>", data[:TEXT_MAX].replace(end, ""), end]
        return "\n".join(lines)


def _takes_target(resolve: Any) -> bool:
    """Whether `resolve` has a free parameter `target` beside the id, which comes first."""
    if load := getattr(resolve, "lazy_load", None):
        resolve = load()
    if isinstance(resolve, functools.partial) and "target" in resolve.keywords:
        return False
    try:
        signature = inspect.signature(resolve)
        signature.bind("id", target=None)
    except (TypeError, ValueError):  # it does not fit, or shows no signature
        return False
    return "target" in signature.parameters


def _line(value: Any, limit: int) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, str) else ""
