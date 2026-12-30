"""One set of checks for both services behind `core.plugins`: the real Manager over an
installation from bare repositories, and the FixtureManager of `actl web serve --fixture`.

Both hold `forecast` (from git, with an earlier version and a newer one to be had), `broken` and
`extender` that requires it, `nixed` and `needs` from `[plugins] paths` (`nixed` turned off,
`needs` requiring `homebox`), `notes` with a missing program, and can be given `homebox`.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from agentctl_core.kernel import config as configs
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import gitsafe, install, manager, ops
from agentctl_core.plugins import trial as trials
from agentctl_core.testing import plugins as helpers
from agentctl_core.web.fixture import FixtureBackend
from agentctl_core.web.fixture.plugins import FixtureManager

URL = "https://example.com/{}.git"
TEXT, FLAG, LIST, DICT = (str,), (bool,), (list,), (dict,)
MAYBE_TEXT = (str, type(None))

OVERVIEW = {
    "plugins": LIST,
    "safe": FLAG,
    "safe_reason": TEXT,
    "restart": FLAG,
    "jobs": LIST,
    "add_allowed": FLAG,
    "index_configured": FLAG,
}
ROW = {
    "id": TEXT,
    "name": TEXT,
    "version": TEXT,
    "description": TEXT,
    "license": TEXT,
    "state": TEXT,
    "reason": TEXT,
    "enabled": FLAG,
    "source": DICT,
    "commit": MAYBE_TEXT,
    "installed": MAYBE_TEXT,
    "requires": LIST,
    "missing": DICT,
    "dependants": LIST,
    "previous": LIST,
    "loaded": (dict, type(None)),
    "restart": FLAG,
    "trial": (dict, type(None)),
    "has_settings": FLAG,
    "settings_note": TEXT,
}
VIEWER_ROW = {key: ROW[key] for key in manager._VIEWER} | {"source": DICT, "missing": DICT}
JOB = {
    "id": TEXT,
    "kind": TEXT,
    "state": TEXT,
    "step": TEXT,
    "started": TEXT,
    "ended": MAYBE_TEXT,
    "result": (dict, type(None)),
    "error": (dict, type(None)),
}
NOTICE = {
    "kind": TEXT,
    "id": TEXT,
    "name": TEXT,
    "version": TEXT,
    "source": DICT,
    "commit": TEXT,
    "date": TEXT,
    "subject": TEXT,
    "manifest_sha": TEXT,
    "requires": DICT,
    "python": LIST,
    "commands": LIST,
    "services": LIST,
    "uses": DICT,
    "update": (dict, type(None)),
    "warnings": LIST,
    "notice_id": TEXT,
    "lines": LIST,
}


def shaped(value: dict, shape: dict) -> None:
    assert set(value) == set(shape)
    for key, kinds in shape.items():
        assert isinstance(value[key], kinds), (key, value[key])


class Real:
    """The real Manager, told that a server runs: this process, with what is installed now."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fetch = gitsafe.fetch

        def redirected(repo: Path, source: gitsafe.Source) -> str:
            local = root / "remotes" / source.url.rsplit("/", 1)[-1]
            return fetch(repo, gitsafe.Source(str(local), source.ref, True))

        monkeypatch.setattr(gitsafe, "fetch", redirected)
        monkeypatch.setattr(trials, "runner", lambda paths: lambda path, concerns: {"ok": True})
        self.root, self.paths = root, Paths.from_env()
        self.paths.config_dir.mkdir(parents=True, exist_ok=True)
        tree = root / "cfg"
        helpers.make_tree(tree / "nixed", "nixed")
        helpers.make_tree(tree / "needs", "needs", requires={"homebox": ""})
        helpers.make_tree(tree / "notes", "notes", commands=["actl-no-such-program"])
        self.paths.config_file.write_text(
            f'[plugins]\npaths = ["{tree}"]\nindexes = ["{root}/remotes/index.git"]\n'
        )
        self.config = configs.load(self.paths)
        self._add("forecast", version="0.0.9")
        self.publish("forecast", version="0.1.0")
        newer = install.check_updates(self.paths, self.config, ["forecast"])[0]
        install.update(self.paths, self.config, newer, trial=None)
        self.publish("forecast", version="0.2.0")
        self._add("broken")
        self._add("extender", requires={"broken": ""})
        ops.disable(self.paths, self.config, ["nixed"])
        self.publish("homebox")
        self.service = manager.Manager(
            self.paths,
            self.config,
            settings_owners=lambda: {"forecast"},
            restart=lambda: None,
            node_hosts=lambda: ["box2", "box3"],
            ask_host=self.ask,
        )
        loaded = {
            r["id"]: {"commit": r["commit"], "version": r["version"]}
            for r in self.service.overview(owner=True)["plugins"]
            if r["state"] == "ok"
        }
        state = {"pid": os.getpid(), "plugins": loaded}
        self.paths.state_dir.mkdir(parents=True, exist_ok=True)
        (self.paths.state_dir / "web.json").write_text(json.dumps(state))

    def publish(self, ident: str, **how: Any) -> None:
        tree = helpers.make_tree(self.root / "src" / ident, ident, **how)
        helpers.git_repo(tree, self.root / "remotes" / f"{ident}.git")

    def _add(self, ident: str, **how: Any) -> None:
        self.publish(ident, **how)
        source = gitsafe.parse_source(URL.format(ident), allow_local=False)
        shown = install.fetch_notice(self.paths, self.config, source)
        install.install(self.paths, self.config, shown, trial=None)

    def ask(self, host: str) -> dict:
        if host == "box3":
            raise Refused("host_down", "box3 did not answer in 5 s")
        return {"plugins": [{"id": "forecast", "version": "0.1.0", "commit": "", "state": "ok"}]}


@pytest.fixture(params=["real", "fixture"])
def found(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(manager, "RESTART_DELAY_S", 0.0)
    if request.param == "real":
        return Real(tmp_path, monkeypatch).service
    made = FixtureManager(FixtureBackend())
    made.delay = 0.0
    return made


def ended(found: manager.Manager, kind: str, **args: Any) -> dict:
    job = found.start(kind, args)
    shaped(job, JOB)
    deadline = time.monotonic() + 30
    while job["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
        job = found.job(job["id"])
    shaped(job, JOB)
    assert job["state"] != "running" and job["ended"]
    return job


def done(found: manager.Manager, kind: str, **args: Any) -> dict:
    job = ended(found, kind, **args)
    assert job["state"] == "done", job["error"]
    return job["result"]


def rows(found: manager.Manager) -> dict[str, dict]:
    return {r["id"]: r for r in found.overview(owner=True)["plugins"]}


def refused(code: str, call: Any, *args: Any, **kw: Any) -> Refused:
    with pytest.raises(Refused) as caught:
        call(*args, **kw)
    assert caught.value.code == code, caught.value.text
    return caught.value


def test_the_list_and_one_plugin(found: manager.Manager) -> None:
    overview = found.overview(owner=True)
    shaped(overview, OVERVIEW | {"indexes": LIST})
    for row in overview["plugins"]:
        shaped(row, ROW)
        shaped(
            row["missing"], {"plugins": LIST, "commands": LIST, "services": LIST, "python": LIST}
        )
    by_id = rows(found)
    assert {"forecast", "broken", "extender", "nixed", "needs", "notes"} <= set(by_id)
    assert by_id["forecast"]["state"] == "ok" and by_id["forecast"]["has_settings"]
    assert by_id["forecast"]["source"]["kind"] == "git" and len(by_id["forecast"]["commit"]) == 40
    assert by_id["forecast"]["previous"][0]["version"] == "0.0.9"
    assert set(by_id["forecast"]["previous"][0]) == {"commit", "version"}
    assert by_id["nixed"]["state"] == "disabled" and by_id["nixed"]["source"]["kind"] == "config"
    assert by_id["needs"]["state"] == "blocked"
    assert by_id["needs"]["reason"] == "requires homebox, which is not installed"
    assert [p["id"] for p in by_id["needs"]["missing"]["plugins"]] == ["homebox"]
    assert set(by_id["notes"]["missing"]["commands"][0]) == {"name", "reason", "optional"}
    assert set(by_id["extender"]["requires"][1]) == {"id", "range", "have", "ok"}
    assert by_id["broken"]["dependants"] == ["extender"]
    info = found.info("forecast", owner=True)
    shaped(info, ROW | {"manifest": DICT})
    assert info["manifest"]["id"] == "forecast"
    with pytest.raises(NotFound, match="no plugin nothing"):
        found.info("nothing", owner=True)


def test_a_viewer_sees_no_source(found: manager.Manager) -> None:
    seen = found.overview(owner=False)
    shaped(seen, OVERVIEW)
    assert seen["add_allowed"] is False and seen["jobs"] == []
    for row in seen["plugins"]:
        shaped(row, VIEWER_ROW)
        assert set(row["source"]) == {"kind"}
    assert "example.com" not in json.dumps(seen)
    shaped(found.info("forecast", owner=False), VIEWER_ROW)


def test_turning_off_and_on(found: manager.Manager) -> None:
    error = refused("dependants", found.disable, "broken", cascade=False)
    assert error.extra["dependants"] == ["extender"]
    answer = found.disable("broken", cascade=True)
    assert answer == {"changed": ["broken", "extender"], "restart": True}
    assert found.disable("broken", cascade=False) == {"changed": [], "restart": False}
    refused("missing_prereq", found.enable, "extender", force=False, cascade=False)
    answer = found.enable("extender", force=False, cascade=True)
    assert set(answer["changed"]) == {"broken", "extender"} and answer["restart"]
    refused("missing_prereq", found.enable, "needs", force=False, cascade=False)
    with pytest.raises(NotFound):
        found.enable("nothing", force=False, cascade=False)
    assert found.needs_proof("nixed") and not found.needs_proof("forecast")


def test_removing(found: manager.Manager) -> None:
    refused("bad_request", found.remove, "nixed", purge=False, cascade=False)
    refused("dependants", found.remove, "broken", purge=False, cascade=False)
    answer = found.remove("broken", purge=True, cascade=True)
    assert set(answer) == {"removed", "kept", "purged", "restart"}
    assert (answer["removed"], answer["purged"], answer["restart"]) == ("broken", True, True)
    gone = rows(found)["broken"]
    shaped(gone, ROW)
    assert (gone["state"], gone["reason"]) == ("pending", "removed; restart to apply")
    with pytest.raises(NotFound):
        found.remove("broken", purge=False, cascade=False)


def test_adding_a_plugin(found: manager.Manager) -> None:
    refused("unsafe_source", found.start, "fetch", {"url": "/tmp/x"})
    refused("unsafe_source", found.start, "fetch", {"url": "file:///x"})
    notice = done(found, "fetch", url=URL.format("homebox"))["notice"]
    shaped(notice, NOTICE)
    assert notice["kind"] == "add" and notice["id"] == "homebox" and notice["lines"]
    assert done(found, "install", notice_id=notice["notice_id"]) == {
        "id": "homebox",
        "restart": True,
    }
    assert rows(found)["homebox"]["state"] == "pending"
    assert rows(found)["needs"]["state"] == "pending"
    refused("notice_changed", found.start, "install", {"notice_id": notice["notice_id"]})
    conflict = ended(found, "fetch", url=URL.format("forecast"))
    assert conflict["state"] == "failed" and conflict["error"]["code"] == "plugin_conflict"


def test_updating_and_going_back(found: manager.Manager) -> None:
    before = rows(found)["forecast"]
    notice = done(found, "check_update", id="forecast")["notice"]
    shaped(notice, NOTICE)
    assert notice["kind"] == "update" and notice["version"] == "0.2.0"
    assert set(notice["update"]) == {
        "from",
        "subjects",
        "more",
        "rewritten",
        "downgrade",
        "changes",
        "files",
    }
    refused("notice_changed", found.start, "install", {"notice_id": notice["notice_id"]})
    args = {"id": "forecast", "notice_id": notice["notice_id"]}
    assert done(found, "update", **args) == {"id": "forecast", "restart": True}
    after = rows(found)["forecast"]
    assert (after["version"], after["state"], after["restart"]) == ("0.2.0", "pending", True)
    assert after["previous"][0] == {"commit": before["commit"], "version": "0.1.0"}
    assert done(found, "rollback", id="forecast") == {"id": "forecast", "restart": True}
    assert rows(found)["forecast"]["version"] == "0.1.0"
    assert done(found, "check_update", id="broken") == {"notice": None}
    failed = ended(found, "rollback", id="broken")
    assert failed["error"]["code"] == "bad_request"
    for kind, ident in (("check_update", "nixed"), ("rollback", "nixed"), ("check_update", "no")):
        with pytest.raises(NotFound, match=f"no installed plugin '{ident}'"):
            found.start(kind, {"id": ident})


def test_the_other_jobs(found: manager.Manager) -> None:
    assert done(found, "restart") == {}
    assert done(found, "sync") == {"restart": True}
    indexes = done(found, "indexes")
    assert set(indexes) == {"indexes", "errors"}
    hosts = done(found, "hosts")["hosts"]
    assert [h["host"] for h in hosts] == ["box2", "box3"]
    assert set(hosts[0]) == {"host", "plugins"} and set(hosts[1]) == {"host", "plugins", "error"}
    assert set(hosts[0]["plugins"][0]) == {"id", "version", "commit", "state"}
    refused("bad_request", found.start, "nothing", {})


def test_one_change_at_a_time(found: manager.Manager) -> None:
    with found._alone():
        refused("busy", found.start, "restart", {})
        refused("busy", found.disable, "forecast", cascade=False)
        refused("busy", found.enable, "nixed", force=False, cascade=False)
        refused("busy", found.remove, "forecast", purge=False, cascade=False)
    with pytest.raises(NotFound):
        found.job("j-00000000")
