"""The route table: every row of the HTTP API with its policy, and the stream workers."""

import pytest

from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.lazy import resolve
from agentctl_core.kernel.paths import Paths
from agentctl_core.web.routes.contrib import ApiRoutes

# method, path: role, human, rate (besides "post"), audit
ROWS = """
POST /login/pair public - pair -
POST /login/{provider}/begin public - authfail -
POST /login/{provider}/verify public - authfail -
GET /api/session viewer - - -
POST /api/session/logout viewer - - -
GET /about/licence public - - -
GET /about/source.tar.gz viewer - - -
GET /api/fleet viewer - - -
GET /api/events viewer - - -
POST /api/watch viewer - watch -
POST /api/continue owner - control -
GET /api/agents/{ref} viewer - - -
GET /api/agents/{ref}/transcript viewer - - -
GET /api/agents/{ref}/tool viewer - - -
GET /api/agents/{ref}/screen viewer - - -
POST /api/agents/{ref}/send owner - - agent.send
POST /api/agents/{ref}/answer owner human answer agent.answer
POST /api/agents/{ref}/kill owner human kill agent.kill
POST /api/agents/{ref}/mark owner - control -
POST /api/agents/{ref}/seen owner - seen -
POST /api/agents/{ref}/pin owner - control -
POST /api/agents/{ref}/label owner - control -
POST /api/agents/{ref}/name owner - control -
POST /api/agents/{ref}/upload owner - upload agent.upload
GET /api/agents/{ref}/outbox viewer - - -
GET /api/agents/{ref}/outbox/{name} viewer - outbox agent.outbox
POST /api/new owner - start agent.start
GET /api/new/choices owner - - -
GET /api/new/complete owner - - -
GET /api/models viewer - - -
GET /api/hosts viewer - - -
GET /api/groups viewer - - -
POST /api/groups owner - layout -
GET /api/history viewer - - -
GET /api/history/lanes viewer - - -
GET /api/history/turn viewer - grep -
GET /api/workspaces viewer - - -
GET /api/notify viewer - - -
POST /api/notify/subscribe viewer - push -
POST /api/notify/unsubscribe viewer - push -
POST /api/notify/settings viewer - push -
POST /api/notify/mute viewer - push -
POST /api/notify/test viewer - pushtest -
POST /api/notify/presence viewer - presence -
GET /sw.js public - - -
GET /manifest.webmanifest public - - -
POST /api/workspaces owner - layout -
POST /api/workspaces/{id}/delete owner - layout workspace.delete
POST /api/workspaces/{id} owner - layout -
GET /api/settings/schema viewer - - -
GET /api/settings viewer - - -
POST /api/settings owner - settings settings
POST /api/pair owner human pairmake pair.create
GET /api/channels owner - - -
POST /api/channels/{id}/code owner human pairmake channel.code
GET /api/devices owner - - -
POST /api/devices/{id}/revoke owner - control device.revoke
POST /api/devices/revoke owner human control device.revoke
POST /api/agents/{ref}/dismiss owner - - -
POST /api/agents/{ref}/undismiss owner - - -
POST /api/agents/{ref}/model owner - control agent.model
GET /api/agents/{ref}/handoff owner - - -
POST /api/agents/{ref}/handoff owner human start agent.handoff
POST /api/agents/{ref}/duplicate owner human start agent.duplicate
POST /api/agents/{ref}/revive owner human start agent.revive
POST /api/agents/{ref}/delete owner human - agent.delete
POST /api/agents/delete-dead owner human - agent.delete_dead
GET /api/search viewer - grep -
GET /api/sessions owner - - -
GET /login/state public - - -
POST /login/setup public - pair -
GET /login/{provider}/callback public - - -
GET /api/login owner - - -
POST /api/login/step-up/begin owner - authfail -
POST /api/login/step-up owner - authfail login.step_up
POST /api/login/{provider}/enrol/begin owner - control -
POST /api/login/{provider}/enrol owner - control login.enrol
POST /api/login/{provider}/remove owner - control login.remove
POST /api/login/recovery owner - control login.recovery
POST /api/login/unblock owner - control login.unblock
POST /api/login/machines/forget owner - control -
GET /api/plugins viewer - - -
GET /api/plugins/{id} viewer - - -
GET /api/plugins/jobs/{job} owner - - -
POST /api/plugins/{id}/enable owner human settings plugins.enable
POST /api/plugins/{id}/disable owner human settings plugins.disable
POST /api/plugins/{id}/remove owner human settings plugins.remove
POST /api/plugins/fetch owner human settings plugins.fetch
POST /api/plugins/install owner human - plugins.install
POST /api/plugins/{id}/check-update owner human settings -
POST /api/plugins/{id}/update owner human - plugins.update
POST /api/plugins/{id}/rollback owner human - plugins.rollback
POST /api/plugins/restart owner human - plugins.restart
POST /api/plugins/hosts owner human - -
POST /api/plugins/sync owner human settings plugins.sync
POST /api/plugins/indexes owner human settings -
"""


@pytest.fixture
def booted():
    paths = Paths.from_env()
    paths.ensure()
    out = boot([CorePoints(), ApiRoutes()], paths=paths, config=config.Config({}))
    yield out
    out.bus.close()


def test_every_row_has_its_route_and_policy(booted):
    routes = {f"{r.method} {r.path}": r for r in booted.points.items("core.routes")}
    expected = [line.split() for line in ROWS.strip().splitlines()]
    assert sorted(routes) == sorted(f"{method} {path}" for method, path, *_ in expected)
    for method, path, role, human, rate, audit in expected:
        policy = routes[f"{method} {path}"].policy
        got = (policy.role, policy.human, policy.rate or "-", policy.audit or "-")
        assert got == (role, human == "human", rate, audit), path
        assert policy.csrf
        if method == "GET":
            assert policy.body == "none", path


def test_what_the_page_sends_by_itself_does_not_use_up_what_a_person_may_do(booted):
    own = {r.path for r in booted.points.items("core.routes") if r.policy.own_rate}
    seen, saved = "/api/agents/{ref}/seen", "/api/workspaces/{id}"
    workspaces = {"/api/workspaces", saved, f"{saved}/delete"}
    assert own == {"/api/watch", seen, "/api/groups", "/api/notify/presence"} | workspaces


def test_every_handler_exists(booted):
    for route in booted.points.items("core.routes"):
        assert callable(resolve(route.handler.__name__)), route.path


def test_the_special_bodies(booted):
    routes = {r.path: r for r in booted.points.items("core.routes")}
    upload = routes["/api/agents/{ref}/upload"].policy
    assert (upload.body, upload.max_body) == ("stream", 100 * 1024 * 1024)
    assert routes["/api/events"].policy.stream
    assert routes["/api/new"].policy.max_body == 1 << 20


def test_setup_mode_step_up_and_body_caps(booted):
    routes = booted.points.items("core.routes")
    enrol = {"/api/login/{provider}/enrol/begin", "/api/login/{provider}/enrol"}
    assert {r.path for r in routes if r.policy.setup_ok} == enrol | {"/login/state", "/login/setup"}
    assert {r.path for r in routes if r.policy.step_up} == enrol | {
        "/api/pair",
        "/api/channels/{id}/code",
        "/api/login/{provider}/remove",
        "/api/login/recovery",
        "/api/login/unblock",
        "/api/login/machines/forget",
        "/api/plugins/fetch",
        "/api/plugins/install",
        "/api/plugins/{id}/update",
        "/api/plugins/{id}/rollback",
        "/api/plugins/sync",
    }
    caps = {r.path: r.policy.max_body for r in routes if r.path.startswith("/login/")}
    assert caps["/login/setup"] == 4096
    assert caps["/login/{provider}/begin"] == caps["/login/{provider}/verify"] == 65536


def test_workers(booted):
    workers = {w.id: w for w in booted.points.items("core.workers")}
    assert set(workers) == {"journal-tail", "sse-reconcile", "turns-poll"}
    assert workers["journal-tail"].every is None
    assert (workers["sse-reconcile"].every, workers["turns-poll"].every) == (5.0, 1.0)
    assert booted.services.require("core.live")
