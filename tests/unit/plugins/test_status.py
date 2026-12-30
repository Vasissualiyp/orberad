"""The rows every surface shows, and doctor's view of them."""

from __future__ import annotations

import importlib.util
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentctl_core import INTERFACE_VERSION
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import BootEntry
from agentctl_core.kernel.errors import NotFound
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import loader, status

# The tree builder of the loader's tests (test modules cannot import each other).
_spec = importlib.util.spec_from_file_location(
    "loader_helpers", Path(__file__).with_name("test_loader.py")
)
helpers = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = helpers
_spec.loader.exec_module(helpers)

DEAD_PID = 2**22 + 1


@pytest.fixture(autouse=True)
def parts(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(loader, "_last", [])
    yield


def web_json(**fields) -> None:
    JsonStore(Paths.from_env().state_dir / "web.json").write({"pid": os.getpid(), **fields})


def rows(conf: Config, **kw) -> dict[str, dict]:
    return {r["id"]: r for r in status.rows(Paths.from_env(), conf, **kw)}


def test_a_row_has_every_field(tmp_path: Path) -> None:
    helpers.make_tree(tmp_path, "one")
    row = rows(helpers.config(tmp_path))["one"]
    assert row == {
        "id": "one",
        "name": "One",
        "version": "0.1.0",
        "description": "A test plugin.",
        "license": "AGPL-3.0-or-later",
        "state": "ok",
        "reason": "",
        "enabled": True,
        "source": {"kind": "config", "path": str(tmp_path / "one")},
        "commit": None,
        "installed": None,
        "requires": [{"id": "core", "range": ">=1,<2", "have": INTERFACE_VERSION, "ok": True}],
        "missing": {"plugins": [], "commands": [], "services": [], "python": []},
        "dependants": [],
        "has_settings": False,
        "settings_note": "",
        "previous": [],
        "loaded": None,
        "restart": False,
        "trial": None,
    }


def test_settings_in_config_toml_are_noted_only_where_there_are_some(tmp_path: Path) -> None:
    helpers.make_tree(tmp_path, "one")
    conf = helpers.config(tmp_path)
    assert rows(conf)["one"]["settings_note"] == ""
    sectioned = helpers.config(tmp_path, one={})
    assert rows(sectioned)["one"]["settings_note"] == "Set in config.toml"
    assert rows(sectioned, settings_owners={"one"})["one"]["settings_note"] == ""


def test_the_lock_entry_shows_in_the_row(tmp_path: Path) -> None:
    entry = helpers.linked(helpers.make_tree(tmp_path, "one"))
    entry |= {
        "installed": "2030-01-01T12:00:00+00:00",
        "previous": [{"commit": "a" * 40, "tree": "sha256:aa", "version": "0.0.9"}],
        "trial": {"ok": True, "at": "2030-01-01T12:00:00+00:00", "reason": ""},
    }
    helpers.write_lock(Paths.from_env(), {"one": entry})
    row = rows(Config({}), settings_owners={"one"})["one"]
    assert row["installed"] == entry["installed"]
    assert row["previous"] == [{"commit": "a" * 40, "version": "0.0.9"}]
    assert row["trial"] == entry["trial"]
    assert (row["has_settings"], row["settings_note"]) == (True, "")


def test_requirements_and_dependants(tmp_path: Path) -> None:
    helpers.make_tree(tmp_path, "base")
    helpers.make_tree(tmp_path, "mid", requires={"base": ""})
    helpers.make_tree(tmp_path, "top", requires={"mid": ""})
    helpers.make_tree(tmp_path, "lost", requires={"homebox": ">=0.2"})
    conf = helpers.config(tmp_path, disabled=["top"])
    got = rows(conf)
    assert got["base"]["dependants"] == ["mid", "top"]
    assert got["lost"]["requires"][1] == {
        "id": "homebox",
        "range": ">=0.2",
        "have": None,
        "ok": False,
    }
    assert got["lost"]["missing"]["plugins"] == [{"id": "homebox"}]
    assert got["mid"]["requires"][1]["ok"]
    found = loader.discover(Paths.from_env(), conf)
    assert status.dependants(found, "base") == ["mid", "top"]
    assert status.dependants(found, "top") == []
    helpers.write_lock(Paths.from_env(), {}, overrides={"mid": {"enabled": False}})
    found = loader.discover(Paths.from_env(), conf)
    assert status.dependants(found, "base") == []


def test_missing_commands_and_services(tmp_path: Path) -> None:
    system = (
        "[system]\n"
        'commands = ["no-such-command", '
        f'{{name = "{sys.executable}", reason = "r", check = ["{sys.executable}", "-c", '
        '"raise SystemExit(1)"]}]\n'
        'services = ["Words only", {name = "Home", reason = "lights", setting = "url"}]\n'
    )
    helpers.make_tree(tmp_path, "one", system=system)
    conf = helpers.config(tmp_path)
    missing = rows(conf)["one"]["missing"]
    assert [c["name"] for c in missing["commands"]] == ["no-such-command"]
    assert missing["services"] == [
        {"name": "Home", "reason": "lights", "setting": "url", "optional": False}
    ]
    wanted = loader.discover(Paths.from_env(), conf)[0].manifest
    checked = status.missing_needs(wanted, {"url": "https://example.com"}, run_checks=True)
    assert [c["name"] for c in checked["commands"]] == ["no-such-command", sys.executable]
    assert checked["services"] == []
    set_url = helpers.config(tmp_path, one={"url": "https://example.com"})
    assert rows(set_url)["one"]["missing"]["services"] == []
    JsonStore(Paths.from_env().state_dir / "settings.json").write(
        {"items": {"one": {"url": "https://example.com"}}}
    )
    assert rows(conf)["one"]["missing"]["services"] == []


def test_a_missing_setting_no_page_changes_is_said_to_be_the_files(tmp_path: Path) -> None:
    services = 'services = [{name = "H", reason = "r", setting = "url"}]'
    helpers.make_tree(tmp_path, "one", system=f"[system]\n{services}\n")
    conf = helpers.config(tmp_path)
    cases = (({"one": set()}, True), ({"one": {"url"}}, False), ({}, None), ({"one"}, None))
    for owners, in_file in cases:
        (service,) = rows(conf, settings_owners=owners)["one"]["missing"]["services"]
        assert service.get("in_file") is in_file, owners


def test_running_state(tmp_path: Path) -> None:
    paths = Paths.from_env()
    assert status.running_state(paths) is None
    web_json(pid=DEAD_PID)
    assert status.running_state(paths) is None
    web_json(plugins={}, safe=True, safe_reason="why")
    assert status.running_state(paths) == {
        "pid": os.getpid(),
        "plugins": {},
        "safe": True,
        "safe_reason": "why",
    }


def test_what_the_server_runs_decides_the_state(tmp_path: Path) -> None:
    for name in ("new", "off", "same", "bad"):
        helpers.make_tree(tmp_path, name)
    conf = helpers.config(tmp_path, disabled=["off"])
    ran = {"commit": None, "version": "0.1.0"}
    running = {"plugins": {"off": ran, "same": ran, "bad": ran, "gone": ran}, "safe": False}
    report = [BootEntry("bad", "bad", "failed", "boom")]
    got = rows(conf, running=running, report=report)
    assert (got["new"]["state"], got["new"]["reason"]) == ("pending", "restart to apply")
    assert got["new"]["restart"] and got["new"]["loaded"] is None
    assert (got["off"]["state"], got["off"]["restart"]) == ("disabled", True)
    assert (got["same"]["state"], got["same"]["restart"]) == ("ok", False)
    assert got["same"]["loaded"] == ran
    assert (got["bad"]["state"], got["bad"]["reason"]) == ("failed", "boom")
    assert (got["gone"]["state"], got["gone"]["restart"]) == ("pending", True)
    unknown = rows(conf, running={"plugins": None, "safe": False})
    assert (unknown["new"]["state"], unknown["new"]["restart"]) == ("ok", False)
    safe = rows(conf, running={"plugins": {}, "safe": True})
    assert (safe["same"]["state"], safe["off"]["state"]) == ("safe", "disabled")


def test_row_finds_one_or_says_so(tmp_path: Path) -> None:
    helpers.make_tree(tmp_path, "one")
    paths, conf = Paths.from_env(), helpers.config(tmp_path)
    assert status.row(paths, conf, "one")["id"] == "one"
    with pytest.raises(NotFound):
        status.row(paths, conf, "two")


def test_doctor_names_what_is_wrong_and_the_fix(tmp_path: Path) -> None:
    helpers.make_tree(tmp_path, "fine")
    helpers.make_tree(tmp_path, "off")
    helpers.make_tree(tmp_path, "needs-off", requires={"off": ""})
    helpers.make_tree(tmp_path, "needs-absent", requires={"homebox": ""})
    helpers.make_tree(tmp_path, "tool", system='[system]\ncommands = ["no-such-command"]\n')
    conf = helpers.config(tmp_path, disabled=["off"])
    report = [BootEntry("fine", "fine", "failed", "boom")]
    checks = status.doctor_rows(Paths.from_env(), conf, report=report)
    got = {c["id"]: (c["status"], c["fix"]) for c in checks}
    assert got == {
        "plugin.fine": ("fail", "actl plugin check fine, or actl plugin disable fine"),
        "plugin.needs-absent": ("fail", "actl plugin add homebox"),
        "plugin.needs-off": ("fail", "actl plugin enable off"),
        "plugin.tool": ("warn", "install no-such-command"),
    }


def test_doctor_reports_safe_mode_once(tmp_path: Path) -> None:
    helpers.make_tree(tmp_path, "one")
    web_json(plugins={}, safe=True, safe_reason="ACTL_SAFE=1")
    checks = status.doctor_rows(Paths.from_env(), helpers.config(tmp_path))
    assert [(c["id"], c["status"], c["detail"]) for c in checks] == [
        ("plugins", "warn", "safe mode: ACTL_SAFE=1")
    ]


def test_doctor_reports_safe_mode_of_this_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ACTL_SAFE", "1")
    checks = status.doctor_rows(Paths.from_env(), helpers.config(tmp_path))
    assert [(c["id"], c["detail"]) for c in checks] == [("plugins", "safe mode: ACTL_SAFE=1")]


def test_a_web_json_of_a_newer_program_means_no_known_server() -> None:
    paths = Paths.from_env()
    paths.state_dir.mkdir(parents=True)
    (paths.state_dir / "web.json").write_text('{"v": 99, "pid": 1}')
    assert status.running_state(paths) is None
