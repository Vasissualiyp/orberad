"""Package data ships beside its modules, not excluded from the wheel."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

import agentctl_core
from agentctl_core.harness import opencode


def test_plugin_file_sits_next_to_the_module() -> None:
    plugin = Path(opencode.__file__).resolve().parent / "plugin" / "index.js"
    assert plugin.is_file() and plugin.stat().st_size > 0


@pytest.mark.parametrize("category", ["animals", "birds", "trees"])
def test_word_lists_sit_next_to_the_package(category: str) -> None:
    words = (
        Path(agentctl_core.__file__).resolve().parent / "agents" / "wordlists" / f"{category}.txt"
    )
    assert words.is_file() and words.stat().st_size > 0


def test_build_config_does_not_exclude_package_data() -> None:
    root = Path(__file__).resolve().parents[3]
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    build = config.get("tool", {}).get("hatch", {}).get("build", {})
    targets = build.get("targets", {})
    excludes = list(build.get("exclude", ()))
    for target in targets.values():
        excludes.extend(target.get("exclude", ()))
    assert not any(pattern.endswith((".js", ".mjs", ".txt")) for pattern in excludes), excludes
