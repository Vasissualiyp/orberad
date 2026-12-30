"""How long the past is kept: rows of the index by class, and the journal's day files."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agentctl_core.kernel.config import Config, merge
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.timeline.index import Index

DAYS = {"short": 7, "normal": 30, "long": 365}
JOURNAL_DAYS = 400
KEEP_AT_LEAST = 2  # days of journal that no setting removes
EVERY = 23 * 3600.0


def settings(paths: Paths, config: Config) -> dict[str, Any]:
    """Config section `[timeline]` overlaid with what was changed in settings.json."""
    items = JsonStore(paths.state_dir / "settings.json").read().get("items")
    changed = items.get("timeline") if isinstance(items, dict) else None
    return merge(config.section("timeline"), changed if isinstance(changed, dict) else {})


def _number(values: Mapping[str, Any], key: str, default: int) -> float:
    value = values.get(key)
    usable = isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
    return value if usable else default


def cutoffs(settings: Mapping[str, Any], now: float) -> dict[str, float]:
    """Per retention class, the time before which its rows go."""
    return {
        name: now - (_number(settings, f"retention_{name}", days) or days) * 86400
        for name, days in DAYS.items()
    }


def prune_journal(directory: Path, keep_days: int, now: float) -> list[str]:
    """Unlink day files older than `keep_days` (0 keeps all); the days removed."""
    if keep_days <= 0:
        return []
    oldest = datetime.fromtimestamp(now, UTC).date() - timedelta(max(keep_days, KEEP_AT_LEAST))
    removed = []
    for day in Journal(directory).days():
        if day < oldest.isoformat():
            (Path(directory) / f"{day}.jsonl").unlink(missing_ok=True)
            removed.append(day)
    return removed


def run(index: Index, journal_dir: Path, settings: Mapping[str, Any], now: float) -> dict[str, Any]:
    """Prune when the last time is 23 hours ago; {"rows": removed, "days": [removed]}."""
    try:
        last = float(index.meta("retention_at") or 0)
    except ValueError:
        last = 0.0
    if 0 <= now - last < EVERY:
        return {"rows": 0, "days": []}
    days = prune_journal(journal_dir, int(_number(settings, "journal_days", JOURNAL_DAYS)), now)
    rows = index.prune(cutoffs(settings, now))
    index.set_meta("retention_at", str(now))
    return {"rows": rows, "days": days}
