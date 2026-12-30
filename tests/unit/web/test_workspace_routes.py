"""The routes of saved workspaces, over the fixture and over the store."""

from __future__ import annotations

import json

import pytest

from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import web
from agentctl_core.web.fixture import FixtureBackend
from agentctl_core.web.routes.contrib import ApiRoutes
from agentctl_core.workspaces import hub

ROOT = {"type": "panel", "id": "p-secret01", "panel": "chat", "state": {"ref": "s3cr3t"}}


@pytest.fixture
def server():
    with web.InProcessServer([ApiRoutes()], FixtureBackend()) as running:
        yield running


def audit() -> list[dict]:
    path = Paths.from_env().auth_dir / "audit.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    return [line for line in lines if line["action"].startswith("workspace.")]


def test_list_order_and_delete(server, monkeypatch: pytest.MonkeyPatch) -> None:
    http = server.session()
    found = http.get("/api/workspaces").json()
    assert found["stale"] is False
    ids = [w["id"] for w in found["workspaces"]]
    ordered = http.post("/api/workspaces", {"order": ids[::-1]}).json()
    assert [w["id"] for w in ordered["workspaces"]] == ids[::-1] and set(ordered) == {"workspaces"}
    gone = http.post(f"/api/workspaces/{ids[0]}/delete", {"expect_rev": 1})
    assert gone.json() == {"deleted": True, "id": ids[0]}
    assert http.post(f"/api/workspaces/{ids[0]}/delete", {}).status == 404
    monkeypatch.setattr(hub, "_stale", True)
    assert http.get("/api/workspaces").json()["stale"] is True


def test_save_and_its_audit_line(server) -> None:
    http = server.session()
    body = {"name": "New", "root": ROOT, "expect_rev": 0}
    saved = http.post("/api/workspaces/w-new", body)
    assert saved.status == 200 and saved.json()["rev"] == 1
    clash = http.post("/api/workspaces/w-new", body)
    assert clash.status == 409 and clash.json()["current"]["rev"] == 1
    http.post("/api/workspaces/w-new/delete", {"expect_rev": 1})
    ok, refused, deleted = audit()
    assert (ok["action"], ok["result"], ok["target"]) == ("workspace.save", "ok", "w-new")
    assert ok["args"] == {"id": "w-new", "rev": 1, "panels": 1}
    assert refused["result"] == "error" and refused["code"] == "conflict"
    assert deleted["action"] == "workspace.delete" and deleted["args"] == {"expect_rev": 1}
    assert "s3cr3t" not in json.dumps(audit())


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/api/workspaces/order", {"name": "n", "root": {}}, 404),
        ("/api/workspaces/delete", {"name": "n", "root": {}}, 404),
        ("/api/workspaces/order/delete", {}, 404),
        ("/api/workspaces/w", {"name": "n", "root": ROOT, "rev": 1}, 400),
        ("/api/workspaces/w", {"name": "n", "root": ROOT, "expect_rev": "1"}, 400),
        ("/api/workspaces/w", {"name": "n", "root": ROOT, "expect_rev": True}, 400),
        ("/api/workspaces/w", {"name": "n"}, 400),
        ("/api/workspaces/w-main/delete", {"expect_rev": 1.5}, 400),
        ("/api/workspaces/w-main/delete", {"other": 1}, 400),
        ("/api/workspaces", {"order": []}, 400),
        ("/api/workspaces", {"order": ["a"] * 31}, 400),
        ("/api/workspaces", {"order": [1]}, 400),
        ("/api/workspaces", {"order": ["a"], "x": 1}, 400),
    ],
)
def test_refused_requests(server, path: str, body: dict, status: int) -> None:
    assert server.session().post(path, body).status == status


def test_viewers_read_and_do_not_write(server) -> None:
    viewer = server.session(role="viewer")
    assert viewer.get("/api/workspaces").status == 200
    for path in ("/api/workspaces", "/api/workspaces/w-main", "/api/workspaces/w-main/delete"):
        assert viewer.post(path, {}).status == 403


def test_too_large_is_413(server, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object) -> None:
        raise Refused("too_large", "a workspace holds at most 65536 bytes")

    monkeypatch.setattr(server.context.backend, "workspace_save", refuse)
    reply = server.session().post("/api/workspaces/w", {"name": "n", "root": {}})
    assert reply.status == 413 and reply.json()["code"] == "too_large"
    assert audit()[-1]["code"] == "too_large"
