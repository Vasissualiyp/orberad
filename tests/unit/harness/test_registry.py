from __future__ import annotations

import subprocess
import sys

import pytest

from agentctl_core.harness import registry
from agentctl_core.kernel.errors import HarnessError, NotFound


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_installed", {})


class Extra:
    def __init__(self, kind: str) -> None:
        self.id = kind


def test_builtin_kinds() -> None:
    assert registry.kinds() == ("claude", "fake", "codex", "opencode")
    for kind in registry.kinds():
        assert registry.get(kind).id == kind
        assert registry.get(kind) is registry.get(kind)


def test_only_the_wanted_harness_is_imported() -> None:
    code = (
        "import sys\n"
        "from agentctl_core.harness import registry\n"
        "assert 'agentctl_core.harness.fake' not in sys.modules\n"
        "assert 'agentctl_core.harness.claude' not in sys.modules\n"
        "registry.get('claude')\n"
        "assert 'agentctl_core.harness.fake' not in sys.modules\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)


@pytest.mark.parametrize("kind", ["gemini", "", "../claude", "Claude"])
def test_unknown_kind(kind: str) -> None:
    with pytest.raises(NotFound):
        registry.get(kind)


def test_install() -> None:
    extra = Extra("other")
    registry.install([extra])
    assert registry.get("other") is extra
    assert registry.kinds() == ("claude", "fake", "codex", "opencode", "other")


@pytest.mark.parametrize("kinds", [["claude"], ["new", "fake"], ["new", "new"]])
def test_install_refuses_duplicates_and_adds_nothing(kinds: list[str]) -> None:
    with pytest.raises(HarnessError):
        registry.install([Extra(kind) for kind in kinds])
    assert registry.kinds() == ("claude", "fake", "codex", "opencode")


def test_install_twice_is_refused() -> None:
    registry.install([Extra("other")])
    with pytest.raises(HarnessError):
        registry.install([Extra("other")])
