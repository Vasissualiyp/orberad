"""The checks plugins add to `orberad doctor` (core.doctor_checks), each within its time.

A check that raises, is late or answers something else is a `fail` line naming the plugin; its
`fix` is shown as text and never run.
"""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from typing import Any

TIMEOUT_S = 3.0
STATUSES = ("ok", "warn", "fail")
TEXT_MAX = 300


def plugin_checks(booted: Any, make: Any, *, timeout_s: float = TIMEOUT_S) -> Iterator[Any]:
    """`make(id, status, detail, fix)` builds doctor's Check."""
    items = booted.points.items("core.doctor_checks")
    if not items:
        return
    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="doctor")
    try:
        jobs = [(item, pool.submit(item.run)) for item in items]
        for item, job in jobs:
            yield make(item.id, *_result(job, timeout_s))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _result(job: Any, timeout_s: float) -> tuple[str, str, str]:
    try:
        found = job.result(timeout=timeout_s)
    except Late:
        return "fail", f"no answer within {timeout_s:g} s", ""
    except Exception as error:
        return "fail", f"the check failed: {type(error).__name__}: {error}"[:TEXT_MAX], ""
    if not isinstance(found, dict) or found.get("status") not in STATUSES:
        return "fail", "the check answered no status of ok, warn or fail", ""
    detail, fix = found.get("detail", ""), found.get("fix", "")
    return found["status"], _text(detail), _text(fix)


def _text(value: Any) -> str:
    return " ".join(str(value).split())[:TEXT_MAX] if isinstance(value, str) else ""
