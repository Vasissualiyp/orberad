from __future__ import annotations

from pathlib import Path

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.types import Event
from agentctl_core.timeline.derive import DeriveCtx
from agentctl_core.timeline.index import Index
from agentctl_core.timeline.retention import cutoffs, prune_journal, run, settings

NOW = 1_767_348_000.0  # 2026-01-02T10:00:00Z
DAY = 86400
CTX = DeriveCtx("box1", {})


def put(journal: Path, age_days: int, name: str, **data) -> None:
    Journal(journal).append(Event(name, data, scope="box1/fake-a", ts=iso(NOW - age_days * DAY)))


def test_cutoffs_by_class() -> None:
    assert cutoffs({}, NOW) == {
        "short": NOW - 7 * DAY,
        "normal": NOW - 30 * DAY,
        "long": NOW - 365 * DAY,
    }
    found = cutoffs({"retention_short": 1, "retention_normal": "x", "retention_long": 0}, NOW)
    assert found["short"] == NOW - DAY and found["normal"] == NOW - 30 * DAY
    assert found["long"] == NOW - 365 * DAY


def test_the_last_two_days_stay_and_zero_keeps_all(tmp_path: Path) -> None:
    for age in (0, 1, 2, 3, 40):
        put(tmp_path, age, "agent.added")
    assert prune_journal(tmp_path, 0, NOW) == []
    assert prune_journal(tmp_path, 10, NOW) == ["2025-11-23"]
    assert prune_journal(tmp_path, 1, NOW) == ["2025-12-30"]
    assert Journal(tmp_path).days() == ["2025-12-31", "2026-01-01", "2026-01-02"]


def test_rows_and_days_go_once_in_23_hours(tmp_path: Path) -> None:
    journal = tmp_path / "journal"
    for age in (0, 8, 31, 500):
        put(journal, age, "host.up", status="ok")  # short
        put(journal, age, "agent.sent", text="x")  # normal
        put(journal, age, "agent.added")  # long
    index = Index(tmp_path / "index.db")
    index.catch_up(journal, CTX)
    assert run(index, journal, {}, NOW) == {"rows": 3 + 2 + 1, "days": ["2024-08-20"]}
    put(journal, 500, "agent.added")
    index.catch_up(journal, CTX)
    assert run(index, journal, {}, NOW + 22 * 3600) == {"rows": 0, "days": []}
    assert run(index, journal, {}, NOW + 23 * 3600)["rows"] == 1
    assert index.meta("retention_at") == str(NOW + 23 * 3600)


def test_without_an_index_nothing_is_made(tmp_path: Path) -> None:
    index = Index(tmp_path / "index.db")
    assert run(index, tmp_path / "journal", {}, NOW) == {"rows": 0, "days": []}
    assert not index.path.exists()


def test_settings_from_config_and_changes(tmp_path: Path) -> None:
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    paths.state_dir.mkdir(parents=True)
    config = Config({"timeline": {"journal_days": 5, "wal": False}})
    (paths.state_dir / "settings.json").write_text(
        '{"v":1,"items":{"timeline":{"journal_days":9}}}'
    )
    assert settings(paths, config) == {"journal_days": 9, "wal": False}
