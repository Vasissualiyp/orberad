"""The plugin routes over HTTP: who may do what, what a viewer sees, and the jobs.

The remotes are bare repositories of this test. The web only takes https and ssh, so
`gitsafe.fetch` is told where each https URL really is; parsing stays the real one.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from agentctl_core.kernel import config as configs
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor
from agentctl_core.plugins import gitsafe, install, lock, manager, ops, pydeps
from agentctl_core.plugins import trial as trials
from agentctl_core.testing import plugins as helpers
from agentctl_core.testing import web
from agentctl_core.web.routes import plugins as routes
from agentctl_core.web.routes.contrib import ApiRoutes

CLICK = {"x-actl-via": "click"}
URL = "https://example.com/{}.git"


class Service:
    id = "test.plugin-service"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def __init__(self, found: manager.Manager) -> None:
        self.found = found

    def register(self, api: Any) -> None:
        api.services.provide("core.plugins", self.found, version="1.0")


class Env:
    def __init__(self, root: Path, config_text: str) -> None:
        self.root = root
        self.paths = Paths.from_env()
        self.paths.config_dir.mkdir(parents=True, exist_ok=True)
        self.paths.config_file.write_text(config_text)
        self.config = configs.load(self.paths)
        self.clock = [0.0]
        self.restarts: list[float] = []
        self.gate = threading.Event()
        self.gate.set()
        self.manager = manager.Manager(
            self.paths,
            self.config,
            settings_owners=lambda: {"demo"},
            restart=self.restart,
            node_hosts=lambda: ["box2"],
            ask_host=lambda host: {"plugins": [{"id": "demo", "version": "0.1.0"}]},
            now=lambda: self.clock[0],
        )

    def restart(self) -> None:
        self.restarts.append(time.monotonic())
        assert self.gate.wait(20)

    def publish(self, ident: str = "demo", **how: Any) -> str:
        tree = helpers.make_tree(self.root / "src" / ident, ident, **how)
        return helpers.git_repo(tree, self.root / "remotes" / f"{ident}.git")

    def installed(self, ident: str = "demo", **how: Any) -> str:
        """Installed from git as the command line would, without a web request."""
        commit = self.publish(ident, **how)
        source = gitsafe.parse_source(URL.format(ident), allow_local=False)
        shown = install.fetch_notice(self.paths, self.config, source)
        install.install(self.paths, self.config, shown, trial=None)
        return commit

    def linked(self, ident: str, **how: Any) -> Path:
        tree = helpers.make_tree(self.root / "linked" / ident, ident, **how)
        ops.link(self.paths, self.config, tree, yes=True)
        ops.disable(self.paths, self.config, [ident])
        return tree


@pytest.fixture
def remotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = gitsafe.fetch

    def fetch(repo: Path, source: gitsafe.Source) -> str:
        name = source.url.rsplit("/", 1)[-1]
        local = gitsafe.Source(str(tmp_path / "remotes" / name), source.ref, True)
        return real(repo, local)

    monkeypatch.setattr(gitsafe, "fetch", fetch)
    monkeypatch.setattr(trials, "runner", lambda paths: lambda path, concerns: {"ok": True})


@pytest.fixture
def env(tmp_path: Path, remotes: None) -> Env:
    return Env(tmp_path, f'[plugins]\nindexes = ["{tmp_path}/remotes/index.git"]\n')


@pytest.fixture
def server(env: Env):
    with web.InProcessServer([ApiRoutes(), Service(env.manager)]) as running:
        yield running


def post(http: web.HttpSession, path: str, body: dict | None = None, **headers: str):
    return http.post(path, body or {}, headers={**CLICK, **headers})


def finished(http: web.HttpSession, reply: Any) -> dict:
    assert reply.status == 200, reply.json()
    job = reply.json()
    deadline = time.monotonic() + 20
    while job["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
        job = http.get(f"/api/plugins/jobs/{job['id']}").json()
    assert job["state"] != "running"
    return job


def fetched(http: web.HttpSession, ident: str = "demo") -> dict:
    job = finished(http, post(http, "/api/plugins/fetch", {"url": URL.format(ident)}))
    assert job["state"] == "done", job["error"]
    return job["result"]["notice"]


# -- policies -------------------------------------------------------------------------------------

POSTS = [r for r in routes.routes() if r.method == "POST"]
STEP_UP = {"fetch", "install", "update", "rollback", "sync"}
BODIES = {
    "fetch": {"url": URL.format("demo")},
    "install": {"notice_id": "n-1"},
    "update": {"notice_id": "n-1"},
}


def name_of(route: Any) -> str:
    return route.path.rsplit("/", 1)[-1].replace("-", "_")


def test_the_table_of_routes() -> None:
    found = {
        f"{r.method} {r.path}": (
            r.policy.role,
            r.policy.human,
            r.policy.rate,
            r.policy.audit,
            r.policy.step_up,
        )
        for r in routes.routes()
    }
    one = "/api/plugins/{id}"
    assert found == {
        "GET /api/plugins": ("viewer", False, None, None, False),
        f"GET {one}": ("viewer", False, None, None, False),
        "GET /api/plugins/jobs/{job}": ("owner", False, None, None, False),
        f"POST {one}/enable": ("owner", True, "settings", "plugins.enable", False),
        f"POST {one}/disable": ("owner", True, "settings", "plugins.disable", False),
        f"POST {one}/remove": ("owner", True, "settings", "plugins.remove", False),
        "POST /api/plugins/fetch": ("owner", True, "settings", "plugins.fetch", True),
        "POST /api/plugins/install": ("owner", True, None, "plugins.install", True),
        f"POST {one}/check-update": ("owner", True, "settings", None, False),
        f"POST {one}/update": ("owner", True, None, "plugins.update", True),
        f"POST {one}/rollback": ("owner", True, None, "plugins.rollback", True),
        "POST /api/plugins/restart": ("owner", True, None, "plugins.restart", False),
        "POST /api/plugins/hosts": ("owner", True, None, None, False),
        "POST /api/plugins/sync": ("owner", True, "settings", "plugins.sync", True),
        "POST /api/plugins/indexes": ("owner", True, "settings", None, False),
    }


@pytest.mark.parametrize("route", POSTS, ids=name_of)
def test_a_viewer_and_a_request_without_a_click_change_nothing(server, env, route) -> None:
    path = route.path.replace("{id}", "demo")
    viewer = post(server.session(role="viewer"), path, BODIES.get(name_of(route)))
    assert (viewer.status, viewer.json()["code"]) == (403, "viewer")
    # what an agent that holds the cookie can send: no mark of a person's click
    silent = server.session().post(path, BODIES.get(name_of(route), {}))
    assert (silent.status, silent.json()["code"]) == (403, "human_only")
    assert env.restarts == [] and not env.paths.plugins_dir.exists()


@pytest.mark.parametrize("route", POSTS, ids=name_of)
@pytest.mark.parametrize(
    "actor",
    [
        Actor("web", agent="a-1", human=True, role="owner"),
        Actor("plugin:demo", human=True, role="owner"),
        Actor("web", human=False, role="owner"),
    ],
    ids=["agent", "plugin", "no person"],
)
def test_the_handlers_refuse_agents_and_plugins_themselves(route, actor) -> None:
    request = type("R", (), {"actor": actor, "params": {"id": "demo"}, "json": {}, "app": None})()
    with pytest.raises(Refused) as caught:
        route.handler(request)
    assert caught.value.code == "human_only"


def test_what_brings_or_changes_code_needs_a_fresh_proof(server, env) -> None:
    http = server.session(fresh=False)
    for path, body in (
        ("/api/plugins/fetch", BODIES["fetch"]),
        ("/api/plugins/install", BODIES["install"]),
        ("/api/plugins/demo/update", BODIES["update"]),
        ("/api/plugins/demo/rollback", {}),
        ("/api/plugins/sync", {}),
    ):
        reply = post(http, path, body)
        assert (reply.status, reply.json()["code"]) == (403, "step_up"), path
    assert {name_of(r) for r in POSTS if r.policy.step_up} == STEP_UP


def test_enabling_a_directory_needs_a_fresh_proof_but_git_does_not(server, env) -> None:
    env.installed("gitp")
    ops.disable(env.paths, env.config, ["gitp"])
    env.linked("here")
    http = server.session(fresh=False)
    refused = post(http, "/api/plugins/here/enable")
    assert (refused.status, refused.json()["code"]) == (403, "step_up")
    assert lock.entry(env.paths, "here")["enabled"] is False
    assert post(http, "/api/plugins/gitp/enable").json()["changed"] == ["gitp"]
    assert post(server.session(), "/api/plugins/here/enable").json()["changed"] == ["here"]
    # and switching off or removing asks for no proof
    assert post(http, "/api/plugins/here/disable").json()["changed"] == ["here"]
    assert post(http, "/api/plugins/here/remove").json()["removed"] == "here"


def test_a_required_directory_that_would_come_on_needs_the_proof(server, env) -> None:
    env.linked("base")
    env.publish("top", requires={"base": ""})
    source = gitsafe.parse_source(URL.format("top"), allow_local=False)
    shown = install.fetch_notice(env.paths, env.config, source)
    ops.enable(env.paths, env.config, ["base"])
    install.install(env.paths, env.config, shown, trial=None)
    ops.disable(env.paths, env.config, ["base"], cascade=True)
    reply = post(server.session(fresh=False), "/api/plugins/top/enable", {"cascade": True})
    assert reply.json()["code"] == "step_up"


def test_a_configured_directory_needs_the_proof(tmp_path: Path, remotes: None) -> None:
    tree = helpers.make_tree(tmp_path / "conf" / "cfg", "cfg")
    env = Env(tmp_path, f'[plugins]\npaths = ["{tree}"]\n')
    ops.disable(env.paths, env.config, ["cfg"])
    with web.InProcessServer([ApiRoutes(), Service(env.manager)]) as running:
        reply = post(running.session(fresh=False), "/api/plugins/cfg/enable")
    assert reply.json()["code"] == "step_up"


# -- what may be sent -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url", ["/tmp/x", "file:///x", "./x", "~/x", "http://example.com/x", "ext::sh -c x"]
)
def test_the_web_takes_no_path_and_no_other_protocol(server, url) -> None:
    reply = post(server.session(), "/api/plugins/fetch", {"url": url})
    assert (reply.status, reply.json()["code"]) == (400, "unsafe_source")


def test_a_password_in_a_url_is_refused_and_not_kept(server, env) -> None:
    url = "https://alice:hunter2@example.com/x.git"
    reply = post(server.session(), "/api/plugins/fetch", {"url": url})
    assert reply.json()["code"] == "unsafe_source" and "hunter2" not in reply.body.decode()
    token = "https://tok3n@example.com/x.git"
    assert post(server.session(), "/api/plugins/fetch", {"url": token}).status == 400
    kept = (env.paths.auth_dir / "audit.jsonl").read_text()
    assert "plugins.fetch" in kept and "hunter2" not in kept and "tok3n" not in kept


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/plugins/install", {"notice_id": "n-1", "url": URL.format("demo")}),
        ("/api/plugins/install", {"notice": {"id": "demo"}}),
        ("/api/plugins/demo/update", {"notice_id": "n-1", "notice": {}}),
        ("/api/plugins/fetch", {"url": URL.format("demo"), "index_id": "demo"}),
        ("/api/plugins/fetch", {}),
        ("/api/plugins/fetch", {"url": URL.format("demo"), "notice": {}}),
        ("/api/plugins/sync", {"force": True}),
        ("/api/plugins/indexes", {"url": URL.format("demo")}),
    ],
)
def test_a_request_says_no_more_than_it_may(server, path, body) -> None:
    reply = post(server.session(), path, body)
    assert (reply.status, reply.json()["code"]) == (400, "bad_request")


# -- the notice and the jobs ----------------------------------------------------------------------


def test_add_update_and_roll_back(server, env) -> None:
    first = env.publish("demo")
    http = server.session()
    shown = fetched(http)
    assert shown["commit"] == first and shown["lines"][0].startswith("Plugin demo")
    assert lock.entry(env.paths, "demo") is None
    install_ = {"notice_id": shown["notice_id"]}
    done = finished(http, post(http, "/api/plugins/install", install_))
    assert done["result"] == {"id": "demo", "restart": False}
    assert lock.entry(env.paths, "demo")["commit"] == first
    used = post(http, "/api/plugins/install", install_)
    assert (used.status, used.json()["code"]) == (409, "notice_changed")

    second = env.publish("demo", version="0.2.0")
    found = finished(http, post(http, "/api/plugins/demo/check-update"))["result"]["notice"]
    assert found["kind"] == "update" and found["commit"] == second
    body = {"notice_id": found["notice_id"]}
    assert finished(http, post(http, "/api/plugins/demo/update", body))["state"] == "done"
    assert lock.entry(env.paths, "demo")["commit"] == second
    assert finished(http, post(http, "/api/plugins/demo/check-update"))["result"] == {
        "notice": None
    }
    back = finished(http, post(http, "/api/plugins/demo/rollback", {"commit": first[:12]}))
    assert back["result"]["id"] == "demo" and lock.entry(env.paths, "demo")["commit"] == first


def test_only_a_notice_that_was_shown_is_taken(server, env) -> None:
    env.installed("other")
    env.publish("demo")
    http = server.session()
    unknown = post(http, "/api/plugins/install", {"notice_id": "n-0000000000000000"})
    assert unknown.json()["code"] == "notice_changed"
    shown = fetched(http)
    body = {"notice_id": shown["notice_id"]}
    wrong_route = post(http, "/api/plugins/demo/update", body)
    assert wrong_route.json()["code"] == "notice_changed"
    env.publish("other", version="0.2.0")
    found = finished(http, post(http, "/api/plugins/other/check-update"))["result"]["notice"]
    for path in ("/api/plugins/demo/update", "/api/plugins/install"):
        reply = post(http, path, {"notice_id": found["notice_id"]})
        assert reply.json()["code"] == "notice_changed", path
    env.clock[0] += manager.NOTICE_TTL_S
    expired = post(http, "/api/plugins/install", body)
    assert (expired.status, expired.json()["code"]) == (409, "notice_changed")
    assert lock.entry(env.paths, "demo") is None


def test_an_index_id_goes_through_the_index(server, env, tmp_path: Path) -> None:
    env.publish("demo")
    index = tmp_path / "index"
    index.mkdir()
    (index / "index.toml").write_text(
        "index = 1\n[[plugin]]\n"
        f'id = "demo"\nname = "Demo"\ndescription = "A demo"\nurl = "{URL.format("demo")}"\n'
    )
    helpers.git_repo(index, tmp_path / "remotes" / "index.git")
    http = server.session()
    job = finished(http, post(http, "/api/plugins/fetch", {"index_id": "demo"}))
    assert job["result"]["notice"]["source"]["url"] == URL.format("demo")
    assert http.get("/api/plugins").json()["indexes"] == [
        {"id": "demo", "name": "Demo", "description": "A demo", "url": URL.format("demo")}
    ]
    lost = finished(http, post(http, "/api/plugins/fetch", {"index_id": "nothing"}))
    assert lost["state"] == "failed" and lost["error"]["code"] == "not_found"


def test_sync_is_a_job(server, env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pydeps, "plan", lambda paths, config, enabled: {"key": "k"})
    http = server.session()
    job = finished(http, post(http, "/api/plugins/sync"))
    assert (job["kind"], job["result"]) == ("sync", {"restart": False})
    assert lock.read(env.paths)["python"] == {"key": "k"}


def write_index(root: Path, *ids: str) -> None:
    tree = root / "index"
    tree.mkdir(exist_ok=True)
    rows = "".join(
        f'[[plugin]]\nid = "{i}"\nname = "{i}"\ndescription = "d"\nurl = "{URL.format(i)}"\n'
        for i in ids
    )
    (tree / "index.toml").write_text(f"index = 1\n{rows}")
    helpers.git_repo(tree, root / "remotes" / "index.git")


def test_the_indexes_are_fetched_when_asked(server, env, tmp_path: Path) -> None:
    write_index(tmp_path, "demo")
    http = server.session()
    before = http.get("/api/plugins").json()
    assert (before["index_configured"], before["indexes"]) == (True, [])
    job = finished(http, post(http, "/api/plugins/indexes"))
    assert job["result"]["errors"] == []
    assert [e["id"] for e in job["result"]["indexes"]] == ["demo"]
    assert http.get("/api/plugins").json()["indexes"] == job["result"]["indexes"]
    write_index(tmp_path, "demo", "lamp")  # the copy is a moment old: fetched all the same
    again = finished(http, post(http, "/api/plugins/indexes"))["result"]
    assert [e["id"] for e in again["indexes"]] == ["demo", "lamp"]
    viewer = server.session(role="viewer").get("/api/plugins").json()
    assert viewer["index_configured"] is True and "indexes" not in viewer
    assert str(tmp_path) not in json.dumps(viewer)


def test_an_index_that_cannot_be_fetched_is_named(server) -> None:
    http = server.session()
    result = finished(http, post(http, "/api/plugins/indexes"))["result"]
    assert result["indexes"] == [] and "index.git" in result["errors"][0]


def test_no_index_configured_is_said(tmp_path: Path, remotes: None) -> None:
    env = Env(tmp_path, "")
    assert env.manager.overview(owner=True)["index_configured"] is False


def test_one_job_at_a_time_and_the_restart_answers_first(server, env) -> None:
    env.installed("demo")
    env.gate.clear()
    http = server.session()
    asked = time.monotonic()
    reply = post(http, "/api/plugins/restart")
    assert reply.json()["state"] == "running" and reply.json()["step"] == "restarting"
    for path, body in (
        ("/api/plugins/fetch", BODIES["fetch"]),
        ("/api/plugins/hosts", {}),
        ("/api/plugins/demo/disable", {}),
        ("/api/plugins/demo/enable", {}),
        ("/api/plugins/demo/remove", {}),
    ):
        busy = post(http, path, body)
        assert (busy.status, busy.json()["code"]) == (409, "busy"), path
    assert http.get("/api/plugins").json()["jobs"][0]["kind"] == "restart"
    assert server.session(role="viewer").get("/api/plugins").json()["jobs"] == []
    env.gate.set()
    assert finished(http, reply)["state"] == "done"
    assert env.restarts[0] - asked >= manager.RESTART_DELAY_S
    assert post(http, "/api/plugins/demo/disable").status == 200


def test_the_other_machines(server) -> None:
    http = server.session()
    job = finished(http, post(http, "/api/plugins/hosts"))
    assert job["result"] == {
        "hosts": [
            {
                "host": "box2",
                "plugins": [{"id": "demo", "version": "0.1.0", "commit": "", "state": ""}],
            }
        ]
    }


def test_unknown_things_are_not_found(server) -> None:
    http = server.session()
    assert http.get("/api/plugins/nothing").status == 404
    assert http.get("/api/plugins/jobs/j-00000000").status == 404
    assert post(http, "/api/plugins/nothing/enable").status == 404
    assert post(http, "/api/plugins/nothing/check-update").status == 404
    assert post(http, "/api/plugins/nothing/rollback").status == 404


def test_without_the_service_the_routes_say_so() -> None:
    with web.InProcessServer([ApiRoutes()]) as running:
        reply = running.session().get("/api/plugins")
    assert (reply.status, reply.json()["code"]) == (501, "planned")


# -- what a viewer sees ---------------------------------------------------------------------------


def test_a_viewer_sees_no_source_path_commit_or_reason(
    tmp_path: Path, remotes: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ACTL_SAFE", "1")
    broken = tmp_path / "nowhere-configured"
    env = Env(tmp_path, f'[plugins]\npaths = ["{broken}"]\nindexes = []\n')
    first = env.installed("demo")
    env.publish("demo", version="0.2.0")
    (shown,) = install.check_updates(env.paths, env.config, ["demo"])
    install.update(env.paths, env.config, shown, trial=None)
    tree = env.linked("here", requires={})
    env.linked("torn").joinpath("plugin.toml").write_text("not toml [")

    def secrets_(data: dict) -> dict:
        data["plugins"]["demo"]["trial"] = {"ok": False, "at": "x", "reason": f"at {tmp_path}"}
        return data

    lock.update(env.paths, secrets_)
    with web.InProcessServer([ApiRoutes(), Service(env.manager)]) as running:
        owner = running.session().get("/api/plugins").json()
        http = running.session(role="viewer")
        seen = http.get("/api/plugins").json()
        one = http.get("/api/plugins/demo").json()
        torn = http.get("/api/plugins/torn").json()
        full = running.session().get("/api/plugins/demo").json()

    second = lock.entry(env.paths, "demo")["commit"]
    everything = json.dumps([seen, one, torn])
    for secret in (str(tmp_path), str(tree), "example.com", first[:12], second[:12], "not toml"):
        assert secret not in everything, secret
    assert "indexes" not in seen and seen["jobs"] == [] and seen["add_allowed"] is False
    assert [row["id"] for row in seen["plugins"]] == ["demo", "here", "torn"]
    assert seen["plugins"][0]["source"] == {"kind": "git"} and "manifest" not in one
    assert seen["plugins"][2]["state"] == "failed" and "reason" not in seen["plugins"][2]
    mine = {row["id"]: row for row in owner["plugins"]}
    assert owner["safe_reason"] == "ACTL_SAFE=1" and seen["safe_reason"] == ""
    assert str(broken) in mine and mine["demo"]["source"]["url"] == URL.format("demo")
    assert mine["demo"]["commit"] == second and mine["demo"]["previous"][0]["commit"] == first
    assert mine["demo"]["has_settings"] is True and "indexes" in owner
    assert full["manifest"]["id"] == "demo" and full["trial"]["reason"].endswith(str(tmp_path))
