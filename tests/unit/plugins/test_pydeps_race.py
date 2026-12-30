"""Two builders of the same packages directory (an enable in each of two processes): the one
that finishes second keeps what the first one put there. Fake uv of test_pydeps."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.plugins.test_pydeps import declared, log, paths, plan, uv

from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import pydeps

__all__ = ["log", "paths", "uv"]  # fixtures

WANTED = declared("one", "actl-absent-a>=0.5")


def other_builder(paths: Paths) -> Path:
    """What the other process leaves: the finished directory, with a mark of its own."""
    final = Path(plan(paths, WANTED)["dir"])
    (final / "theirs").write_text("")
    return final


def test_a_directory_finished_meanwhile_stays(
    paths: Paths, uv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, turns = pydeps._install, []

    def install(*args, **kwargs):
        done = real(*args, **kwargs)
        if not turns:
            turns.append(None)  # the other builder's own build is not interrupted
            turns[0] = other_builder(paths)
        return done

    monkeypatch.setattr(pydeps, "_install", install)
    value = plan(paths, WANTED)
    assert (Path(value["dir"]) / "theirs").is_file()  # not set aside under a server using it


def test_two_builders_that_rename_at_the_same_moment(
    paths: Paths, uv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other one comes between our look at the directory and our rename."""
    real, turns = Path.rename, []

    def rename(self: Path, target):
        if self.name == "site" and not turns:
            turns.append(None)
            turns[0] = other_builder(paths)
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    value = plan(paths, WANTED)
    final = Path(value["dir"])
    assert turns == [final] and (final / "theirs").is_file()
    assert value["resolved"] and pydeps._holds(final, final.name, ["actl-absent-a>=0.5"])
