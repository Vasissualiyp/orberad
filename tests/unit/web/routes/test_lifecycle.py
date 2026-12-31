"""Handoff, duplicate, delete, revive, search, the sessions, the small new actions and the bulk
revoke over a real server with the fixture backend."""

import pytest

from orberad.testing import web
from orberad.web.fixture import Fixture, FixtureBackend, data
from orberad.web.routes.contrib import ApiRoutes
from orberad.web.sse.hub import Hub

WORKING = f"/api/agents/box1/{data.KEYS['question']}"
DEAD = f"box1/{data.KEYS['dead']}"
SURE = {"confirm": True, "via": "click"}


@pytest.fixture
def world():
    with web.InProcessServer([ApiRoutes()], FixtureBackend(), hub=Hub) as server:
        yield server


def card(http, ref):
    return http.get(f"/api/agents/{ref}").json()["card"]


def code(reply):
    return reply.json()["code"]


def test_handoff(world) -> None:
    http = world.session()
    preview = http.get(f"{WORKING}/handoff?kind=codex").json()
    assert preview["defaults"]["kind"] == "codex" and preview["brief"].startswith("# Handoff")
    assert preview["transcript"]["turns"] > 0
    without = http.get(f"{WORKING}/handoff?transcript=0").json()
    assert without["transcript"]["turns"] == 0 and without["brief"] == preview["brief"]
    assert code(http.post(f"{WORKING}/handoff", {"via": "click"})) == "confirm_required"
    assert code(http.post(f"{WORKING}/handoff", SURE | {"mark_old": "working"})) == "bad_request"
    body = SURE | {"kind": "codex", "note": "go on", "transcript": False, "mark_old": "done"}
    out = http.post(f"{WORKING}/handoff", body).json()
    assert out["card"]["handoff_from"]["ref"] == out["from"]["ref"]
    assert out["from"]["word"] == "done"
    assert out["card"]["group_id"] == out["from"]["group_id"]
    first = http.get(f"/api/agents/{out['card']['ref']}/transcript").json()["turns"][0]["text"]
    assert "go on" in first and "without its conversation" in first


def test_a_handoff_that_stops_the_source_names_the_state_it_was_seen_in(world) -> None:
    http = world.session()
    body = SURE | {"close_source": True}
    assert code(http.post(f"{WORKING}/handoff", body)) == "bad_request"
    source = card(http, WORKING.removeprefix("/api/agents/"))
    out = http.post(f"{WORKING}/handoff", body | {"expect_since": source["state_since"]}).json()
    assert out["from"]["word"] == "dead" and out["card"]["word"] != "dead"


def test_duplicate_and_revive(world) -> None:
    http = world.session()
    copy = http.post(f"{WORKING}/duplicate", SURE | {"prompt": "again"}).json()["card"]
    assert copy["cwd"] == card(http, WORKING.removeprefix("/api/agents/"))["cwd"]
    dead = card(http, DEAD)
    assert dead["resumable"]
    body = SURE | {"expect_since": dead["state_since"]}
    assert http.post(f"/api/agents/{DEAD}/revive", body).json()["card"]["word"] == "idle"
    assert card(http, DEAD)["state"] == "idle"


def test_delete(world) -> None:
    http = world.session()
    since = card(http, DEAD)["state_since"]
    tried = http.post("/api/agents/delete-dead", {"refs": [DEAD], "dry_run": True, "via": "click"})
    assert tried.json()["results"][0]["eligible"] and tried.json()["deleted"] == 0
    refused = http.post("/api/agents/delete-dead", {"refs": [DEAD], "via": "click"})
    assert code(refused) == "confirm_required"
    empty = http.post("/api/agents/delete-dead", SURE | {"refs": []})
    assert code(empty) == "bad_request"
    out = http.post(f"/api/agents/{DEAD}/delete", SURE | {"expect_since": since})
    assert out.json() == {"deleted": True, "ref": DEAD}
    assert http.get(f"/api/agents/{DEAD}").status == 404
    past = http.get("/api/sessions?q=&limit=200").json()["sessions"]
    assert any(s["session_id"] == "session-09" and s["ref"] is None for s in past)


def test_search_sessions_and_features(world) -> None:
    viewer = world.session(role="viewer")
    assert viewer.get("/api/search?q=tests&limit=3").json()["hits"]
    assert code(viewer.get("/api/search")) == "bad_request"
    assert viewer.get("/api/sessions").status == 403
    assert viewer.get(f"{WORKING}/handoff").status == 403
    rows = world.session().get("/api/sessions?host=box1&kind=codex").json()["sessions"]
    assert rows and {(s["host"], s["kind"]) for s in rows} == {("box1", "codex")}
    assert viewer.get("/api/session").json()["features"]["handoff"] is True


def test_model_dismiss_and_fit(world) -> None:
    http = world.session()
    ref = f"box1/{data.KEYS['handoff']}"
    changed = http.post(f"/api/agents/{ref}/model", {"model": "gpt-5-mini"})
    assert changed.json()["card"]["model"] == "gpt-5-mini"
    banned = f"/api/agents/box2/{data.KEYS['multiselect']}/model"
    assert code(http.post(banned, {"model": "open-1-pro"})) == "denied_model"
    fake = f"/api/agents/box1/{data.KEYS['marked']}/model"
    assert code(http.post(fake, {"model": "fake-1"})) == "unsupported"
    working = card(http, f"box1/{data.KEYS['stream']}")
    refused = http.post(f"/api/agents/{working['ref']}/dismiss", {})
    assert code(refused) == "busy"
    assert http.post(f"/api/agents/{DEAD}/dismiss", {}).json()["card"]["dismissed"]
    assert not http.post(f"/api/agents/{DEAD}/undismiss", {}).json()["card"]["dismissed"]
    pane = http.get(f"/api/agents/box1/{data.KEYS['stream']}/screen?fit=1&cols=90&rows=30").json()
    assert (pane["fit"], pane["cols"], pane["rows"]) == (True, 90, 30)
    held = http.get(f"{WORKING}/screen?fit=1&cols=90&rows=30").json()
    assert (held["fit"], held["why"]) == (False, "attached client")


def test_answering_many_agents_in_a_row_is_not_held_up(world) -> None:
    http = world.session()
    body = {"expect_since": "old", "confirm": True, "via": "click", "choice": "1"}
    path = f"/api/agents/box1/{data.KEYS['permission']}/answer"
    assert {http.post(path, body).status for _ in range(20)} == {409}


def test_the_lines_of_the_audit_log(world) -> None:
    http = world.session()
    http.post("/api/agents/delete-dead", {"refs": [DEAD], "dry_run": True, "via": "click"})
    http.post(f"{WORKING}/duplicate", SURE | {"prompt": "again"})
    lines = [line for line in world.context.audit.tail(100) if line["action"].startswith("agent.")]
    assert [line["action"] for line in lines] == ["agent.delete_dead", "agent.duplicate"]
    assert lines[0]["args"]["dry_run"] is True and lines[1]["target"].startswith("box1/")


def test_a_new_agent_may_have_any_model_that_is_not_denied(world) -> None:
    http = world.session()
    body = {"kind": "opencode", "cwd": "~/src/demo-project", "via": "click"}
    assert http.post("/api/new", body | {"model": "my-own"}).json()["card"]["model"] == "my-own"
    assert code(http.post("/api/new", body | {"model": "open-1-pro"})) == "denied_model"
    assert code(http.post("/api/new", body | {"kind": "fake", "resume": "x"})) == "unsupported"


def test_new_in_a_group(world) -> None:
    http = world.session()
    gid = http.get("/api/groups").json()["groups"][0]["id"]
    body = {"kind": "claude", "cwd": "~/src/demo-project", "group": gid, "via": "click"}
    assert http.post("/api/new", body).json()["card"]["group_id"] == gid
    assert http.post("/api/new", body | {"group": "g-none"}).status == 404


def test_revoke_several_devices(world) -> None:
    http = world.session()
    world.session(role="viewer")
    devices = http.get("/api/devices").json()["devices"]
    own = next(d["id"] for d in devices if d["current"])
    other = next(d["id"] for d in devices if not d["current"])
    body = {"ids": [other, "gone"], "via": "click"}
    assert code(http.post("/api/devices/revoke", body)) == "confirm_required"
    out = http.post("/api/devices/revoke", body | {"confirm": True}).json()
    assert [d["id"] for d in out["revoked"]] == [other] and out["self"] is False
    mine = {"ids": [own], "confirm": True, "via": "click"}
    assert code(http.post("/api/devices/revoke", mine)) == "confirm_required"
    assert http.post("/api/devices/revoke", mine | {"confirm_self": True}).json()["self"]
    assert http.get("/api/devices").status == 401


def test_the_fixture_takes_a_host_down_and_up() -> None:
    fixture = Fixture()
    with web.InProcessServer([ApiRoutes(), fixture]) as server:
        http = server.session()
        path = "/api/x/fixture/host"

        def box2() -> bool:
            return next(h.up for h in fixture.backend.hosts() if h.name == "box2")

        assert http.post(path, {"host": "box2", "up": False}).status == 200
        assert box2() is False
        http.post("/api/x/fixture/step", {"seconds": 60})
        assert box2() is False, "the story must not bring back a host held down"
        http.post(path, {"host": "box2", "up": True})
        assert box2() is True
        assert http.post(path, {"host": "nowhere", "up": True}).status == 404
        assert http.post(path, {"host": "box1", "up": False}).status == 400


def test_watching_and_seeing_many_agents_leaves_room_for_a_message(world) -> None:
    http = world.session()
    for _ in range(50):
        assert http.post("/api/watch", {"agents": [DEAD]}).status == 204
        assert http.post(f"{WORKING}/seen", {}).status == 200
    assert http.post(f"{WORKING}/send", {"text": "hello"}).status == 200
    assert {http.post("/api/watch", {"agents": []}).status for _ in range(260)} == {204, 429}
    assert http.post(f"{WORKING}/send", {"text": "again"}).status == 200


def test_signing_out_others_spares_the_callers_own_machine(world, monkeypatch) -> None:
    from orberad.auth.login import LoginService

    seen = []
    revoke = LoginService.revoke

    def spy(self, device_id, **kwargs):
        seen.append(kwargs.get("keep"))
        return revoke(self, device_id, **kwargs)

    monkeypatch.setattr(LoginService, "revoke", spy)
    http = world.session()
    world.session()
    world.session()
    devices = http.get("/api/devices").json()["devices"]
    own = next(d["id"] for d in devices if d["current"])
    first, second = (d["id"] for d in devices if not d["current"])
    http.post(f"/api/devices/{first}/revoke", {"via": "click"})
    http.post("/api/devices/revoke", {"ids": [second], "confirm": True, "via": "click"})
    assert seen == [own, own]


def test_the_devices_answer_says_the_time_its_times_are_measured_from(world) -> None:
    http = world.session()
    answer = http.get("/api/devices").json()
    assert answer["now"] >= max(d["created"] for d in answer["devices"])
