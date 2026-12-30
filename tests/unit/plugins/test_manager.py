"""plugins.manager: the jobs, the kept notices and what the web server is given of them."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

import pytest

from agentctl_core import builtin
from agentctl_core.kernel import config as configs
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import manager, pydeps
from agentctl_core.testing import plugins as helpers


class Env:
    def __init__(self) -> None:
        self.paths = Paths.from_env()
        self.clock = [100.0]
        self.asked: dict = {}
        self.restart = lambda: None

    def _restart_as_set(self) -> None:
        self.restart()  # a test changes it after the manager is made

    def make(self, **how) -> manager.Manager:
        how.setdefault("restart", self._restart_as_set)
        return manager.Manager(
            self.paths,
            configs.Config({}),
            settings_owners=set,
            now=lambda: self.clock[0],
            **how,
        )


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Env:
    monkeypatch.setattr(manager, "RESTART_DELAY_S", 0.0)
    return Env()


def ended(found: manager.Manager, job: dict) -> dict:
    deadline = time.monotonic() + 10
    while job["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
        job = found.job(job["id"])
    assert job["state"] != "running"
    return job


def notice(number: int, kind: str = "add") -> dict:
    return {"notice_id": f"n-{number}", "kind": kind, "id": "demo", "python": []}


def test_only_so_many_notices_are_kept_and_not_for_ever(env: Env) -> None:
    found = env.make()
    for number in range(manager.MAX_KEPT + 1):
        found._keep(notice(number))
    assert len(found._notices) == manager.MAX_KEPT
    with pytest.raises(Refused, match="show the notice again"):
        found._take("n-0", None)
    assert found._take("n-1", None)["notice_id"] == "n-1"
    env.clock[0] += manager.NOTICE_TTL_S - 1
    assert found._take("n-2", None)
    env.clock[0] += 1
    with pytest.raises(Refused):
        found._take("n-3", None)


def test_ended_jobs_are_forgotten_by_age_and_by_number(env: Env) -> None:
    found = env.make()
    jobs = []
    for _ in range(manager.MAX_KEPT + 3):
        env.clock[0] += 0.001
        jobs.append(ended(found, found.start("restart", {})))
    assert len(found._jobs) <= manager.MAX_KEPT + 1
    with pytest.raises(NotFound):
        found.job(jobs[0]["id"])
    assert found.job(jobs[-1]["id"])["state"] == "done"
    env.clock[0] += manager.JOB_TTL_S + 1
    with pytest.raises(NotFound):
        found.job(jobs[-1]["id"])


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (Refused("trial_failed", "demo did not start"), ("trial_failed", "demo did not start")),
        (ActlError("the disk is full"), ("error", "the disk is full")),
        (
            OSError("cannot write /home/alice/secret"),
            ("internal", "internal error; see the server log"),
        ),
        (SystemExit(3), ("internal", "internal error; see the server log")),
    ],
    ids=["refused", "our error", "unexpected", "exit"],
)
def test_a_failed_job_says_why_and_frees_the_place(env: Env, error, expected) -> None:
    found = env.make()

    def fail() -> None:
        raise error

    env.restart = fail
    job = ended(found, found.start("restart", {}))
    assert job["state"] == "failed" and job["result"] is None and job["ended"]
    assert (job["error"]["code"], job["error"]["text"]) == expected
    env.restart = lambda: None
    assert ended(found, found.start("restart", {}))["state"] == "done"


def test_a_refusal_before_the_start_leaves_no_job_and_no_claim(env: Env) -> None:
    found = env.make()
    for kind, args in (("fetch", {"url": "/tmp/x"}), ("nothing", {})):
        with pytest.raises(Refused):
            found.start(kind, args)
    assert found._jobs == {}
    assert ended(found, found.start("restart", {}))["state"] == "done"


def test_without_a_way_to_restart_it_says_so(env: Env) -> None:
    with pytest.raises(Refused) as caught:
        env.make(restart=None).start("restart", {})
    assert caught.value.code == "unsupported"


def test_a_running_job_does_not_keep_the_process(env: Env) -> None:
    code = (
        "import threading, time\n"
        "from agentctl_core.kernel import config\n"
        "from agentctl_core.kernel.paths import Paths\n"
        "from agentctl_core.plugins import manager\n"
        "manager.RESTART_DELAY_S = 0.0\n"
        "started = threading.Event()\n"
        "def stuck():\n"
        "    started.set()\n"
        "    time.sleep(3600)\n"
        "found = manager.Manager(Paths.from_env(), config.Config({}), settings_owners=set,\n"
        "                        restart=stuck)\n"
        "found.start('restart', {})\n"
        "assert started.wait(10)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], env=os.environ.copy(), timeout=60, check=False
    )
    assert done.returncode == 0


def test_sync_writes_what_is_needed(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pydeps, "plan", lambda paths, config, enabled: {"key": "k"})
    found = env.make()
    job = ended(found, found.start("sync", {}))
    assert job["result"] == {"restart": False}
    assert found._paths.plugins_dir.joinpath("lock.json").read_text().count('"k"') == 1


def test_another_machine_is_not_believed(env: Env) -> None:
    def ask(host: str) -> dict:
        if host == "box3":
            raise Refused("host_down", "box3 cannot be reached")
        return {"plugins": ["junk", {"id": "a" * 500, "version": None, "extra": 1}] * 300}

    found = env.make(node_hosts=lambda: ["box2", "box3"], ask_host=ask)
    hosts = ended(found, found.start("hosts", {}))["result"]["hosts"]
    assert len(hosts[0]["plugins"]) == manager.MAX_LISTED // 2
    assert hosts[0]["plugins"][0] == {"id": "a" * 80, "version": "", "commit": "", "state": ""}
    assert hosts[1] == {"host": "box3", "plugins": [], "error": "box3 cannot be reached"}


def booted(backend: str, surface: str = "web"):
    paths = Paths.from_env()
    paths.ensure()
    config = configs.load(paths)
    found = builtin.contributors(
        config=config, env=dict(os.environ), backend=backend, surface=surface
    )
    return boot(found, paths=paths, config=config, surface=surface)


def test_the_real_server_gets_the_service(tmp_path) -> None:
    tree = helpers.make_tree(
        tmp_path / "demo",
        "demo",
        body=(
            "from agentctl_core.kernel.contrib import SettingsSchema\n\n\n"
            "class Plugin:\n"
            "    id = owner = 'demo'\n\n"
            "    def register(self, api):\n"
            "        schema = {'type': 'object', 'properties': {}}\n"
            "        item = SettingsSchema('demo', 'Demo', schema)\n"
            "        api.points.contribute('core.settings', item)\n"
        ),
    )
    helpers.home_with(tree, Paths.from_env().home)
    server = booted("real")
    try:
        found = server.services.require("core.plugins", ">=1,<2")
        rows = found.overview(owner=True)["plugins"]
        assert [(r["id"], r["has_settings"]) for r in rows] == [("demo", True)]
        assert found._node_hosts() == [] and found._restart is not None
    finally:
        server.bus.close()


def test_a_command_gets_no_service() -> None:
    server = booted("real", "cli")
    try:
        assert server.services.get("core.plugins") is None
    finally:
        server.bus.close()


def test_the_step_of_a_job_follows_the_trial(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    release = threading.Event()
    job = {"step": "writing"}

    def run(path, concerns) -> dict:
        seen.append(job["step"])
        release.set()
        return {"ok": True}

    monkeypatch.setattr(manager.trials, "runner", lambda paths: run)
    assert env.make()._trial(job)("p", set()) == {"ok": True}
    assert seen == ["trial start"] and job["step"] == "writing" and release.is_set()


def test_a_viewer_row_has_no_url_of_a_missing_plugin() -> None:
    row = dict.fromkeys(manager._VIEWER, "")
    row["source"] = {"kind": "git", "url": "https://example.com/a.git"}
    row["missing"] = {"plugins": [{"id": "b", "url": "https://example.com/b.git"}], "python": []}
    row |= {"commit": "c" * 40, "reason": "r", "trial": {}, "previous": [], "loaded": {}}
    seen = manager._public(row)
    assert seen["missing"] == {"plugins": [{"id": "b"}], "python": []}
    assert seen["source"] == {"kind": "git"}
    assert not {"commit", "reason", "trial", "previous", "loaded"} & set(seen)
