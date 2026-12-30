"""core.doctor_checks: a plugin's lines in `actl doctor`."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

import pytest

from agentctl_core.cli import doctor, doctorplugins
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import DoctorCheck
from agentctl_core.kernel.corepoints import CorePoints, define_core_points
from agentctl_core.kernel.errors import PointError
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.points import Points
from agentctl_core.tmux import server as tmux


class Checks:
    id = owner = "sample-x"

    def __init__(self, *items: DoctorCheck) -> None:
        self.items = items

    def register(self, api: Any) -> None:
        for item in self.items:
            api.points.contribute("core.doctor_checks", item)


def lines(*items: DoctorCheck, timeout_s: float = 3.0) -> list[doctor.Check]:
    found = boot([CorePoints(), Checks(*items)], paths=Paths.from_env(), config=Config())
    return list(doctorplugins.plugin_checks(found, doctor.Check, timeout_s=timeout_s))


def test_answers_become_lines_cut_to_size() -> None:
    good = DoctorCheck("sample-x.token", lambda: {"status": "ok", "detail": "set\nfine"})
    bad = DoctorCheck(
        "sample-x.box",
        lambda: {"status": "warn", "detail": "d" * 900, "fix": "run sample-x login"},
    )
    assert lines(good, bad) == [
        doctor.Check("sample-x.token", "ok", "set fine", ""),
        doctor.Check("sample-x.box", "warn", "d" * 300, "run sample-x login"),
    ]


def test_failing_late_and_strange_checks_fail_with_the_reason() -> None:
    release = threading.Event()
    items = (
        DoctorCheck("sample-x.boom", lambda: 1 / 0),
        DoctorCheck("sample-x.late", lambda: release.wait(5) and {"status": "ok"}),
        DoctorCheck("sample-x.odd", lambda: {"status": "fine"}),
    )
    try:
        found = lines(*items, timeout_s=0.2)
    finally:
        release.set()
    assert [(c.id, c.status) for c in found] == [
        ("sample-x.boom", "fail"),
        ("sample-x.late", "fail"),
        ("sample-x.odd", "fail"),
    ]
    assert "ZeroDivisionError" in found[0].detail and "0.2 s" in found[1].detail


def test_they_come_after_cores_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tmux, "socket_root", lambda: tmp_path / "sockets")
    monkeypatch.setenv("PATH", os.environ["PATH"])
    item = DoctorCheck("sample-x.token", lambda: {"status": "fail", "detail": "no token"})
    found = boot([CorePoints(), Checks(item)], paths=Paths.from_env(), config=Config())
    every = list(doctor.run_checks(found))
    assert every[-1] == doctor.Check("sample-x.token", "fail", "no token", "")


def test_ids_carry_the_owner() -> None:
    points = Points()
    define_core_points(points)
    points.contribute("core.doctor_checks", DoctorCheck("sample-x.a", dict), owner="sample-x")
    with pytest.raises(PointError):
        points.contribute("core.doctor_checks", DoctorCheck("other.a", dict), owner="sample-x")
    assert lines(DoctorCheck("other.token", dict)) == []  # the plugin failed to start instead
