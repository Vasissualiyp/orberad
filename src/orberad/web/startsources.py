"""The rows of chips a start form offers: the options of `core.start_sources`, for one form.

All sources together get BUDGET_S; one that is late, raises or answers something else is left
out and logged. An option only fills fields of the form: what `fill` may name is FILL.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_for
from typing import Any

BUDGET_S = 0.3
OPTIONS_MAX = 12
FILL = (
    "kind",
    "host",
    "cwd",
    "model",
    "worktree",
    "tmux_session",
    "group",
    "join_project",
    "prompt",
)
TEXT_MAX = {"id": 64, "label": 80, "detail": 200, "disabled": 200}
FILL_MAX = 4096  # characters of one filled value (a prompt); others are far shorter

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="start-sources")
_log = logging.getLogger("orberad.web")


def collect(items: Any, ctx: dict[str, Any], *, budget_s: float = BUDGET_S) -> tuple[dict, ...]:
    """[{"id", "label", "options": [...]}] of the sources that answered in time, in boot order."""
    items = tuple(items)
    if not items:
        return ()
    started = time.monotonic()
    futures: list[Future] = [_pool.submit(item.options, dict(ctx)) for item in items]
    wait_for(futures, timeout=budget_s)
    found = []
    for item, future in zip(items, futures, strict=True):
        if not future.done():
            future.cancel()
            took = (time.monotonic() - started) * 1000
            _log.warning("start source %s skipped: not done after %.0f ms", item.id, took)
            continue
        try:
            options = _options(future.result())
        except Exception:
            _log.exception("start source %s failed", item.id)
            continue
        found.append({"id": item.id, "label": _text(item.label, 80), "options": options})
    return tuple(found)


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value).split())[:limit]


def _options(answer: Any) -> list[dict[str, Any]]:
    if not isinstance(answer, (list, tuple)):
        raise TypeError(f"not a list: {type(answer).__name__}")
    out = []
    for raw in answer[:OPTIONS_MAX]:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not raw["id"]:
            raise TypeError("an option needs an id")
        disabled = raw.get("disabled")
        fill = raw.get("fill") if isinstance(raw.get("fill"), dict) else {}
        out.append(
            {
                "id": _text(raw["id"], TEXT_MAX["id"]),
                "label": _text(raw.get("label") or raw["id"], TEXT_MAX["label"]),
                "detail": _text(raw.get("detail") or "", TEXT_MAX["detail"]),
                "disabled": None if not disabled else _text(disabled, TEXT_MAX["disabled"]),
                "fill": {
                    name: value[:FILL_MAX]
                    for name, value in fill.items()
                    if name in FILL and isinstance(value, str)
                },
            }
        )
    return out
