"""Test isolation for every test of the repository: `agentctl_core.testing.isolation`, the same
pytest plugin that plugins' tests use, plus the markers of this repository's test folders."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# homeguard is opt-in (a plugin names it beside isolation); this repository has it on
pytest_plugins = ["agentctl_core.testing.isolation", "agentctl_core.testing.homeguard"]


def pytest_collection_modifyitems(config, items):
    for item in items:
        parts = Path(str(item.fspath)).relative_to(ROOT).parts
        if "e2e" in parts[:2]:
            item.add_marker(pytest.mark.e2e)
        if "integration" in parts[:2]:
            item.add_marker(pytest.mark.integration)
