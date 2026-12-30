"""`actl hook install|uninstall|status --global` on a settings file of the test's own."""

from __future__ import annotations

import io
import json
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import rails
from agentctl_core.auth.contrib import Auth
from agentctl_core.cli import hookinstall, main
from agentctl_core.cli.contrib import Commands
from agentctl_core.harness.claude.launch import EVENTS
from agentctl_core.harness.contrib import Harnesses
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths

FOREIGN = {
    "model": "m1",
    "hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "notify-me"}]}],
        "PreCompact": [],
    },
}


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    return tmp_path / "claude" / "settings.json"


def run(*argv: str) -> SimpleNamespace:
    contributors = [CorePoints(), Harnesses(), Auth(), Commands()]
    booted = boot(contributors, paths=Paths.from_env(), config=Config())
    out, err = io.StringIO(), io.StringIO()
    status = main.run(["hook", *argv], booted, out, err)
    return SimpleNamespace(status=status, out=out.getvalue(), err=err.getvalue())


def seed(settings: Path, data: object = FOREIGN) -> str:
    settings.parent.mkdir(exist_ok=True)
    text = json.dumps(data, indent=2) + "\n"
    settings.write_text(text)
    settings.chmod(0o640)
    return text


def backups(settings: Path) -> list[Path]:
    return sorted(settings.parent.glob("settings.json.actl-backup-*"))


def test_install_into_nothing(settings: Path) -> None:
    done = run("install", "--global", "--yes", "--json")
    report = json.loads(done.out)
    assert done.status == 0 and report["changed"] and "+++" in report["diff"]
    hooks = json.loads(settings.read_text())["hooks"]
    assert set(hooks) == set(EVENTS)
    command = hooks["Stop"][0]["hooks"][0]["command"]
    assert command.endswith("-P -m agentctl_core.hook claude Stop --global")
    assert hooks["PostToolUse"][0]["matcher"] == "AskUserQuestion"
    assert stat.S_IMODE(settings.stat().st_mode) == 0o600 and backups(settings) == []


def test_foreign_entries_stay_and_uninstall_restores_the_file(settings: Path) -> None:
    before = seed(settings)
    done = run("install", "--global", "--yes")
    assert done.status == 0 and "+++ " in done.out and "agentctl_core.hook" in done.out
    hooks = json.loads(settings.read_text())["hooks"]
    assert hooks["Stop"][0] == FOREIGN["hooks"]["Stop"][0] and len(hooks["Stop"]) == 2
    assert stat.S_IMODE(settings.stat().st_mode) == 0o640
    (backup,) = backups(settings)
    assert backup.read_text() == before and stat.S_IMODE(backup.stat().st_mode) == 0o600
    again = run("install", "--global", "--json")  # nothing to change, so nothing to ask
    assert json.loads(again.out) == {"file": str(settings), "changed": False, "diff": ""}
    listed = json.loads(run("status", "--global", "--json").out)["entries"]
    assert [entry["event"] for entry in listed].count("Stop") == 1 and len(listed) == len(EVENTS)
    assert run("uninstall", "--global", "--yes").status == 0
    assert settings.read_text() == before
    assert "no global hooks" in run("status", "--global").out


def test_asks_first(settings: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = seed(settings)
    done = run("install", "--global")
    assert done.status == 2 and settings.read_text() == before and backups(settings) == []
    monkeypatch.setattr(sys, "stdin", Terminal("n\n"))
    assert run("install", "--global").status == 1 and settings.read_text() == before
    monkeypatch.setattr(sys, "stdin", Terminal("y\n"))
    assert run("install", "--global").status == 0 and settings.read_text() != before


@pytest.mark.parametrize("text", ["{not json", "[1]", '{"hooks": []}', '{"hooks": {"Stop": 1}}'])
def test_a_file_that_is_not_understood_is_left_alone(settings: Path, text: str) -> None:
    settings.parent.mkdir()
    settings.write_text(text)
    assert run("install", "--global", "--yes").status == 2
    assert settings.read_text() == text and backups(settings) == []


def test_a_symlinked_file_stays_a_link(settings: Path, tmp_path: Path) -> None:
    target = tmp_path / "dotfiles.json"
    target.write_text("{}")
    settings.parent.mkdir()
    settings.symlink_to(target)
    assert run("install", "--global", "--yes").status == 0
    assert settings.is_symlink() and "agentctl_core.hook" in target.read_text()


def test_refusals(settings: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done = run("install")
    assert done.status == 2 and "nothing to do" in done.err
    assert run("install", "--global", "--kind", "codex", "--yes").status == 3
    monkeypatch.setenv("ACTL_AGENT", "claude-x")
    assert run("install", "--global", "--yes").status == 3
    assert not settings.exists() and hookinstall.settings_file() == settings


def test_the_files_indentation_and_this_state_directory_are_kept(
    settings: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.parent.mkdir()
    before = json.dumps(FOREIGN, indent=4) + "\n"
    settings.write_text(before)
    monkeypatch.setenv("ACTL_HOME", str(tmp_path / "my state"))
    assert run("install", "--global", "--yes").status == 0
    text = settings.read_text()
    assert text.startswith('{\n    "model"')
    command = json.loads(text)["hooks"]["Stop"][1]["hooks"][0]["command"]
    assert command.startswith(f"ACTL_HOME='{tmp_path / 'my state'}' ")
    assert run("uninstall", "--global", "--yes").status == 0 and settings.read_text() == before


def test_a_file_changed_while_asking_is_not_overwritten(
    settings: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(settings)

    def meanwhile(question: str) -> bool:
        settings.write_text(json.dumps({"model": "m2"}) + "\n")  # Claude Code saved it
        return True

    monkeypatch.setattr(hookinstall.fields, "confirm", meanwhile)
    done = run("install", "--global")
    assert done.status != 0 and json.loads(settings.read_text()) == {"model": "m2"}
