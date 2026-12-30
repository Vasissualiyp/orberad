"""`orberad plugin check` and the trial boot."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from orberad.kernel import config as configs
from orberad.kernel.errors import NotFound
from orberad.kernel.paths import Paths
from orberad.plugins import lint, trial


def _env() -> tuple[Paths, object]:
    paths = Paths.from_env()
    return paths, configs.load(paths)


MANIFEST = """manifest = 1
id = "{id}"
name = "Demo"
version = "0.1.0"
description = "A demo."
license = "AGPL-3.0-or-later"

[requires]
core = ">=1,<2"

[entry]
python = "{entry}"
"""

PLUGIN = """class Plugin:
    id = owner = "demo"

    def register(self, api):
        pass


def contributor():
    return Plugin()
"""


def _tree(root: Path, *, code: str = PLUGIN, entry: str = "orberad_demo:contributor") -> Path:
    files = {
        "plugin.toml": MANIFEST.format(id="demo", entry=entry),
        "src/orberad_demo/__init__.py": code,
        "LICENSE": "text",
        "README.md": "text",
        "pyproject.toml": "",
        "tests/test_nothing.py": "",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _texts(result: dict, level: str = "error") -> str:
    return "\n".join(p["text"] for p in result["problems"] if p["level"] == level)


def _check(target: object) -> dict:
    return lint.check(*_env(), None if target is None else str(target))


def test_a_good_tree(tmp_path: Path) -> None:
    tree = _tree(tmp_path / "good")
    (tree / ".git").mkdir()
    (tree / "src/orberad_demo/__pycache__").mkdir()
    result = _check(tree)
    assert result["problems"] == []
    assert result["ok"]
    assert [(e["owner"], e["status"]) for e in result["boot"]] == [("demo", "ok")]


@pytest.mark.parametrize(
    ("remove", "level", "text"),
    [
        ("plugin.toml", "error", "plugin.toml is missing"),
        ("LICENSE", "error", "licence file is missing"),
        ("src/orberad_demo/__init__.py", "error", "__init__.py is missing"),
        ("README.md", "warning", "README.md is missing"),
        ("pyproject.toml", "warning", "pyproject.toml is missing"),
    ],
)
def test_layout(tmp_path: Path, remove: str, level: str, text: str) -> None:
    tree = _tree(tmp_path / "t")
    (tree / remove).unlink()
    result = _check(tree)
    assert text in _texts(result, level)
    assert result["ok"] is (level == "warning")


def test_a_bad_manifest_and_no_directory(tmp_path: Path) -> None:
    tree = _tree(tmp_path / "t")
    (tree / "plugin.toml").write_text("manifest = ")
    assert "plugin.toml" in _texts(_check(tree))
    assert "is not a directory" in _texts(_check(tmp_path / "nothing"))


def test_files_an_installation_refuses(tmp_path: Path) -> None:
    tree = _tree(tmp_path / "t")
    (tree / "link").symlink_to("README.md")
    (tree / "-x").write_text("")
    (tree / "a:b").write_text("")
    (tree / "readme.md").write_text("")
    with open(tree / "big", "wb") as file:
        file.truncate(lint.MAX_FILE + 1)
    (tree / "static").mkdir()
    result = _check(tree)
    errors = _texts(result)
    for text in ("link: symbolic", "'-x'", "'a:b'", "differ only in case", "big: larger"):
        assert text in errors
    assert "static files are only served" in _texts(result, "warning")


def test_modules_beside_the_package(tmp_path: Path) -> None:
    tree = _tree(tmp_path / "t")
    (tree / "src" / "yaml.py").write_text("")
    result = _check(tree)
    assert _texts(result) == "src/yaml.py: src/ holds only the plugin's package"
    assert not result["ok"] and result["boot"] == []


def test_entry_without_a_file(tmp_path: Path) -> None:
    result = _check(_tree(tmp_path / "t", entry="orberad_demo.gone:contributor"))
    assert "orberad_demo.gone has no file" in _texts(result)
    assert result["boot"] == []


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (PLUGIN.replace("pass", "raise RuntimeError('broken')"), "failed: broken"),
        ("raise SystemExit(3)", "failed: SystemExit: 3"),
        (PLUGIN.replace('owner = "demo"', 'owner = "other"'), "failed: owner must be demo"),
    ],
)
def test_the_trial_boot_counts(tmp_path: Path, code: str, text: str) -> None:
    result = _check(_tree(tmp_path / "t", code=code))
    assert not result["ok"]
    assert text in _texts(result)


def _install(tree: Path, *, enabled: bool = True, digest: str | None = None) -> None:
    paths = Paths.from_env()
    paths.plugins_dir.mkdir(parents=True, exist_ok=True)
    entry = {"source": {"kind": "linked", "path": str(tree)}, "enabled": enabled, "tree": digest}
    data = {"v": 1, "rev": 1, "plugins": {"demo": entry}, "overrides": {}, "python": {}}
    (paths.plugins_dir / "lock.json").write_text(json.dumps(data))


def test_installed_by_id_and_all(tmp_path: Path) -> None:
    _install(_tree(tmp_path / "t"), enabled=False)
    before = (Paths.from_env().plugins_dir / "lock.json").read_text()
    result = _check("demo")
    assert result["ok"], result
    assert result["boot"][0]["status"] == "ok"
    assert (Paths.from_env().plugins_dir / "lock.json").read_text() == before
    assert _check(None) == {"ok": True, "problems": [], "boot": []}
    _install(tmp_path / "t")
    assert [e["owner"] for e in _check(None)["boot"]] == ["demo"]
    with pytest.raises(NotFound):
        _check("absent")


def test_changed_files_of_an_installation(tmp_path: Path) -> None:
    _install(_tree(tmp_path / "t"), digest="sha256:then")
    assert "differ from what was installed" in _texts(_check("demo"))
    assert "demo: the files differ" in _texts(_check(None))


def _stand_in(monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    monkeypatch.setattr(trial, "child_argv", lambda *args: [sys.executable, "-c", code, *args])


ANSWER = 'print(\'{"report": [], "light": []}\')'


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("pass", "it gave no answer"),
        ("print('hello')", "it gave no answer"),
        ("print('[1]')", "it gave no answer"),
        ("raise SystemExit(3)", "it stopped the process: exit 3"),
        ("import os; os.kill(os.getpid(), 9)", "it stopped the process: signal 9"),
        ('print(\'{"ok": false, "reason": "no", "boot": []}\')', "no"),
        ("print('x' * 3_000_000); " + ANSWER, ""),
    ],
)
def test_trial_answers(monkeypatch: pytest.MonkeyPatch, code: str, reason: str) -> None:
    _stand_in(monkeypatch, code)
    result = trial.run(Paths.from_env())
    assert (result["ok"], result["reason"], result["report"]) == (not reason, reason, [])
    assert result["at"]


def test_trial_report(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = {"id": "a", "owner": "a", "status": "failed", "reason": "broken"}
    off = {"id": "b", "owner": "b", "status": "skipped", "reason": "disabled in config"}
    answer = json.dumps({"report": [entry, off], "light": [entry]})
    _stand_in(monkeypatch, f"print({answer!r})")
    result = trial.run(Paths.from_env())
    assert (result["report"], result["light"]) == ([entry, off], [entry])
    assert result["reason"] == "a failed: broken"


def test_trial_arguments_and_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen = tmp_path / "seen"
    code = (
        "import json, os, sys; "
        f"open({str(seen)!r}, 'w').write(json.dumps([sys.argv[1:], 'ORBERAD_SAFE' in "
        f"os.environ])); " + ANSWER
    )
    _stand_in(monkeypatch, code)
    monkeypatch.setenv("ORBERAD_SAFE", "1")
    assert trial.run(Paths.from_env(), path=tmp_path / "p", lock=tmp_path / "l")["ok"]
    args, safe = json.loads(seen.read_text())
    assert args[:3] == ["plugin", "_trial", "--json"]
    assert args[3:] == ["--lock", str(tmp_path / "l"), "--path", str(tmp_path / "p")]
    assert not safe


def _gone(pid: int) -> bool:
    for _ in range(100):
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
        except (FileNotFoundError, ProcessLookupError):  # the second: it went during the read
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


SPAWN = (
    "import subprocess, sys, time; "
    "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
    "open({file!r}, 'w').write(str(p.pid)); "
)


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="needs /proc")
@pytest.mark.parametrize(
    ("then", "timeout", "reason"),
    [
        ("time.sleep(60)", 3.0, "it did not finish loading in 3 s"),
        (
            "sys.stdout.close(); os.close(1); time.sleep(60)",
            3.0,
            "it did not finish loading in 3 s",
        ),
        (ANSWER, 30.0, ""),  # the grandchild holds the pipe open
    ],
)
def test_trial_kills_the_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, then: str, timeout: float, reason: str
) -> None:
    file = tmp_path / "pid"
    _stand_in(monkeypatch, "import os; " + SPAWN.format(file=str(file)) + then)
    started = time.monotonic()
    assert trial.run(Paths.from_env(), timeout=timeout)["reason"] == reason
    assert time.monotonic() - started < 15
    assert _gone(int(file.read_text()))


@pytest.mark.skipif(not hasattr(os, "waitid"), reason="needs waitid")
@pytest.mark.parametrize("code", [ANSWER, "import time; time.sleep(60)"])
def test_the_group_is_killed_before_its_number_is_free(
    monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    seen = []
    kill = trial._kill

    def looked_at(pid: int) -> None:
        # raises ChildProcessError for a child that was reaped
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        seen.append(pid)
        kill(pid)

    _stand_in(monkeypatch, code)
    monkeypatch.setattr(trial, "_kill", looked_at)
    trial.run(Paths.from_env(), timeout=3.0)
    assert len(seen) == 1


def test_a_stopping_server_ends_the_trial_that_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A job's thread is not cleaned up when the server stops: stop_all ends its child."""
    _stand_in(monkeypatch, "import time; time.sleep(60)")
    monkeypatch.setattr(trial, "_stopping", threading.Event())  # this process goes on
    got: list[dict] = []
    worker = threading.Thread(target=lambda: got.append(trial.run(Paths.from_env(), timeout=60)))
    worker.start()
    deadline = time.monotonic() + 20
    while not trial._running and time.monotonic() < deadline:
        time.sleep(0.02)
    trial.stop_all()
    worker.join(20)
    assert not worker.is_alive()
    assert got[0]["reason"] == "it stopped the process: signal 9"
    assert not trial._running
