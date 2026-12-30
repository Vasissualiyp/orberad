"""Which trial results keep the server from restarting (web/restart.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import trial
from agentctl_core.testing import plugins as helpers
from agentctl_core.web import restart


def entry(ident: str, status: str = "ok", reason: str = "") -> dict:
    return {"id": ident, "owner": ident, "status": status, "reason": reason}


def server(*loaded: str, failed: tuple[str, ...] = ()) -> dict:
    boot = [entry(i, "failed" if i in failed else "ok") for i in loaded]
    return {"plugins": {i: {} for i in loaded}, "boot": boot}


def answering(monkeypatch: pytest.MonkeyPatch, *report: dict, reason: str = "") -> list[set]:
    asked: list[set] = []

    def run(paths, *, concerns):
        asked.append(set(concerns))
        return {"ok": not reason, "reason": reason, "report": list(report)}

    monkeypatch.setattr(trial, "run", run)
    return asked


def judge(running: dict) -> str:
    """ "" when the restart may go on, else why not."""
    try:
        restart._trial(Paths.from_env(), running)
    except Refused as refused:
        assert refused.code == "trial_failed"
        return refused.text
    return ""


def test_a_running_plugin_that_would_fail_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    bad = entry("lamps", "failed", "no lamps")
    asked = answering(monkeypatch, entry("core"), bad, reason="lamps failed: no lamps")
    assert judge(server("lamps", "sample")) == (
        "lamps will not load: no lamps; the server was not restarted"
    )
    assert asked == [{"lamps", "sample"}]


def test_what_fails_already_or_is_new_stops_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    report = [entry("old", "failed", "x"), entry("new", "failed", "y")]
    asked = answering(monkeypatch, *report, reason="old failed: x")
    assert judge(server("old", "sample", failed=("old",))) == ""
    assert asked == [{"sample"}]


def test_a_trial_without_a_boot_to_judge_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    answering(monkeypatch, reason="plugin new did not finish loading in 30 s")
    assert "did not finish loading" in judge(server())


def test_a_running_plugin_that_may_not_load_is_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A plugin whose requirement went away has no line in any boot report."""
    tree = helpers.make_tree(tmp_path / "demo", "demo", requires={"gone": ""})
    helpers.home_with(tree, Paths.from_env().home)
    answering(monkeypatch, entry("core"))
    assert "demo will not load: requires gone, which is not installed" in judge(server("demo"))
    assert judge(server()) == ""
