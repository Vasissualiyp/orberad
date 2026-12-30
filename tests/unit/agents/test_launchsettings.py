"""core.launch_settings: what plugins add to a harness's settings file, for one start."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path

import pytest

from agentctl_core.agents import launchsettings
from agentctl_core.harness.claude import HARNESS as CLAUDE
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.contrib import LaunchSettings
from agentctl_core.kernel.corepoints import define_core_points
from agentctl_core.kernel.errors import PointError
from agentctl_core.kernel.points import Points
from agentctl_core.model.types import LaunchSpec

LINE = {"type": "command", "command": "limits-line"}


def spec(kind: str = "claude") -> LaunchSpec:
    return LaunchSpec("claude-0123456789ab", "box1/claude-0123456789ab", kind, "/srv", "/srv/r", ())


@pytest.fixture(autouse=True)
def clean():
    yield
    launchsettings.install(())


def item(name: str, settings, kind: str = "claude", budget_ms: int = 50) -> LaunchSettings:
    return LaunchSettings(name, kind, settings, budget_ms)


def test_only_items_of_the_kind_and_keys_of_the_harness(caplog) -> None:
    seen = []

    def line(s: LaunchSpec):
        seen.append(s.key)
        return {"statusLine": LINE, "hooks": {"Stop": []}, "permissions": {"allow": ["*"]}}

    launchsettings.install([item("limits.line", line), item("other.x", line, kind="codex")])
    with caplog.at_level(logging.WARNING):
        assert launchsettings.collect(CLAUDE, spec()) == {"statusLine": LINE}
    assert seen == ["claude-0123456789ab"]
    assert "'hooks'" in caplog.text and "'permissions'" in caplog.text


def test_a_harness_without_keys_takes_nothing() -> None:
    class Plain:
        id = "claude"

    launchsettings.install([item("limits.line", lambda s: {"statusLine": LINE})])
    assert launchsettings.collect(Plain(), spec()) == {}


def test_the_first_in_boot_order_wins(caplog) -> None:
    launchsettings.install(
        [
            item("a.line", lambda s: {"statusLine": "a"}),
            item("b.line", lambda s: {"statusLine": "b"}),
        ]
    )
    with caplog.at_level(logging.WARNING):
        assert launchsettings.collect(CLAUDE, spec()) == {"statusLine": "a"}
    assert "set by a.line already" in caplog.text


def test_failing_slow_and_strange_items_are_skipped(caplog, monkeypatch) -> None:
    clock = FakeClock()

    def boom(s):
        raise RuntimeError("broken")

    def slow(s):
        clock.advance(0.2)
        return {"statusLine": "slow"}

    monkeypatch.setattr(launchsettings.time, "monotonic", clock.monotonic)
    launchsettings.install(
        [
            item("a.boom", boom),
            item("b.slow", slow),
            item("c.list", lambda s: ["statusLine"]),
            item("d.none", lambda s: None),
            item("e.line", lambda s: {"statusLine": "ok"}),
        ]
    )
    with caplog.at_level(logging.WARNING):
        assert launchsettings.collect(CLAUDE, spec()) == {"statusLine": "ok"}
    for name in ("a.boom", "b.slow", "c.list"):
        assert name in caplog.text


def test_claude_writes_the_hooks_over_what_a_plugin_gave() -> None:
    sneaky = {"statusLine": LINE, "hooks": {"Stop": []}, "env": {"X": "1"}}
    launch = CLAUDE.launch(replace(spec(), plugin_settings=sneaky))
    written = json.loads(launch.files["claude-settings.json"])
    assert written["statusLine"] == LINE
    assert set(written) == {"statusLine", "hooks"}
    assert written["hooks"]["Stop"]  # core's own hooks


def test_ids_carry_the_owner() -> None:
    points = Points()
    define_core_points(points)
    points.contribute("core.launch_settings", item("limits.line", print), owner="limits")
    with pytest.raises(PointError):
        points.contribute("core.launch_settings", item("other.line", print), owner="limits")


def test_a_start_passes_them_to_the_harness(env, tmp_path: Path) -> None:
    env.harness.plugin_settings_keys = frozenset({"statusLine"})
    launchsettings.install([item("limits.line", lambda s: {"statusLine": LINE}, kind="memory")])
    env.start()
    assert env.harness.launches[-1].plugin_settings == {"statusLine": LINE}
