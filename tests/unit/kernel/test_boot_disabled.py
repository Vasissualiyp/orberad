from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import BootError
from agentctl_core.kernel.paths import Paths


@dataclass
class Plugin:
    id: str
    owner: str
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    registered: list[str] = field(default_factory=list)

    def register(self, api: Any) -> None:
        self.registered.append(self.id)


def run(plugins: list[Plugin], disabled: Any) -> Booted:
    return boot(plugins, paths=Paths.from_env(), config=Config(), disabled=disabled)


def report(booted: Booted) -> dict[str, tuple[str, str]]:
    return {e.id: (e.status, e.reason) for e in booted.report}


def test_disabled_owners_and_what_requires_them_are_skipped() -> None:
    plugins = [
        Plugin("core.x", "core"),
        Plugin("a1", "a"),
        Plugin("a2", "a"),
        Plugin("b", "b", requires=("a",)),
        Plugin("c", "c", requires=("b",)),
        Plugin("d", "d", optional=("a",)),
    ]
    found = report(run(plugins, ["a", "nothing-installed"]))
    assert found == {
        "core.x": ("ok", ""),
        "a1": ("skipped", "disabled in config"),
        "a2": ("skipped", "disabled in config"),
        "b": ("skipped", "requires a, which is disabled"),
        "c": ("skipped", "requires b, which was skipped"),
        "d": ("ok", ""),
    }
    assert [p.id for p in plugins if p.registered] == ["core.x", "d"]


def test_nothing_is_disabled_by_default() -> None:
    booted = boot([Plugin("a", "a")], paths=Paths.from_env(), config=Config())
    assert report(booted) == {"a": ("ok", "")}


def test_core_cannot_be_disabled() -> None:
    with pytest.raises(BootError, match="core cannot be disabled"):
        run([Plugin("core.x", "core")], ["a", "core"])
