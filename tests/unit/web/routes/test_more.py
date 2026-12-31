"""New agents, models, groups, history, workspaces, settings and the about pages."""

import io
import tarfile
from types import SimpleNamespace

import pytest

from orberad.kernel.contrib import SettingsSchema
from orberad.model.types import Card, HostRef, Page, Registry, Workspace
from orberad.testing import web
from orberad.web.backend import DirListing, KindInfo, ModelInfo, StartOptions
from orberad.web.routes import about
from orberad.web.routes.contrib import ApiRoutes

CARD = Card("box1/fake-a", "box1", "fake-a", "abcd", "fake", "working", "working", "t0")


class Backend:
    epoch = "a1b2c3"

    def __init__(self):
        self.calls = []

    def subscribe(self, fn):
        return lambda: None

    def start(self, spec):
        self.calls.append(spec)
        return CARD

    def start_options(self, **more):
        return StartOptions((HostRef("box1", local=True),), (KindInfo("fake", "Fake"),))

    def complete_dir(self, **more):
        return DirListing("/home/alice/", "s", ("src",), True)

    def models(self, *, kind, host=None):
        return (ModelInfo(f"{kind}-1"),)

    def groups(self):
        return Registry(rev=2)

    def group_op(self, op, args, actor, expect_rev):
        self.calls.append((op, dict(args), expect_rev))
        return Registry(rev=3)

    def timeline(self, *args):
        self.calls.append(args)
        return Page((), cursor="c")

    def workspaces(self):
        return (Workspace("w", "W"),)

    def workspace_save(self, ident, name, root, expect_rev, actor):
        return Workspace(ident, name, rev=(expect_rev or 0) + 1, root=dict(root))

    def settings(self):
        return {"rev": 1, "values": {"core": {}}}

    def settings_save(self, owner, values, expect_rev, actor):
        return {"rev": 2, "values": {owner: dict(values)}}


class Schemas:
    id, owner = "sample", "sample"

    def register(self, api):
        schema = SettingsSchema("sample", "server", {"type": "object"})
        api.points.contribute("core.settings", schema)


@pytest.fixture
def world():
    backend = Backend()
    with web.InProcessServer([ApiRoutes(), Schemas()], backend) as server:
        events = []
        server.booted.bus.subscribe("settings.*", events.append)
        yield SimpleNamespace(server=server, backend=backend, http=server.session(), events=events)


def test_new(world):
    body = {"kind": "fake", "cwd": "~", "prompt": "go", "name": "n", "model": None, "junk": 1}
    body["via"] = "click"
    reply = world.http.post("/api/new", body)
    assert reply.status == 200 and reply.json()["card"]["ref"] == "box1/fake-a"
    spec = world.backend.calls[0]
    assert (spec.kind, spec.cwd, spec.prompt, spec.name, spec.model) == (
        "fake",
        "~",
        "go",
        "n",
        None,
    )
    assert spec.actor.surface == "web"
    for bad in ({"kind": "fake"}, {"cwd": "~"}, {"kind": "fake", "cwd": "~", "prompt": 3}):
        http = world.server.session()  # starting is rate limited per device
        assert http.post("/api/new", bad | {"via": "click"}).status == 400


def test_a_start_needs_a_click_or_a_key(world):
    body = {"kind": "fake", "cwd": "~", "prompt": "go"}
    for more, headers in (({}, {}), ({"via": "script"}, {}), ({}, {"x-orberad-via": "api"})):
        http = world.server.session()  # starting is rate limited per device
        reply = http.post("/api/new", body | more, headers)
        assert (reply.status, reply.json()["code"]) == (403, "human_only"), (more, headers)
    assert world.backend.calls == []
    marks = (({"x-orberad-via": "key"}, {}, "key"), ({}, {"via": "click"}, "click"))
    for headers, more, via in marks:
        assert world.server.session().post("/api/new", body | more, headers).status == 200
        actor = world.backend.calls[-1].actor
        assert (actor.human, actor.via, bool(actor.device)) == (True, via, True)


def test_a_viewer_and_a_foreign_page_start_nothing(world):
    body = {"kind": "fake", "cwd": "~", "via": "click"}
    assert world.server.session(role="viewer").post("/api/new", body).status == 403
    foreign = {"origin": "https://example.com"}
    assert world.server.session().post("/api/new", body, foreign).status == 403
    assert world.backend.calls == []


def test_a_prompt_has_a_limit(world):
    body = {"kind": "fake", "cwd": "~", "prompt": "é" * 50_000, "via": "click"}
    assert world.http.post("/api/new", body).status == 200
    body["prompt"] += "x"
    reply = world.http.post("/api/new", body)
    assert reply.status == 400 and reply.json()["code"] == "bad_request"


def test_start_choices(world):
    assert world.http.get("/api/new/choices?kind=fake").json()["kinds"][0]["id"] == "fake"
    assert world.http.get("/api/new/complete?path=s").json()["entries"] == ["src"]
    assert world.http.get("/api/models?kind=fake").json()["models"][0]["id"] == "fake-1"
    assert world.http.get("/api/models").status == 400
    viewer = world.server.session(role="viewer")
    assert viewer.get("/api/new/choices").status == 403
    assert viewer.get("/api/new/complete?path=/").status == 403
    assert viewer.get("/api/models?kind=fake").status == 200


def test_groups(world):
    assert world.http.get("/api/groups").json()["rev"] == 2
    reply = world.http.post("/api/groups", {"op": "rename", "expect_rev": 2, "name": "n"})
    assert reply.json()["rev"] == 3
    assert world.backend.calls[-1] == ("rename", {"name": "n"}, 2)
    for body in ({}, {"op": "Bad Op"}, {"op": "new", "expect_rev": "2"}):
        assert world.http.post("/api/groups", body).status == 400
    world.backend.group_op = lambda *args: 1 / 0
    assert world.http.post("/api/groups", {"op": "merge"}).status == 500
    results = {e["action"]: e["result"] for e in world.server.context.audit.tail(10)}
    assert results["group.rename"] == "ok" and results["group.merge"] == "error"


def test_layout_has_its_own_higher_rate(world):
    limiter = world.server.context.limiter
    device = world.http.get("/api/devices").json()["devices"][0]["id"]
    for _ in range(20):
        assert limiter.allow(device, ["group"])[0]
    assert world.http.post("/api/groups", {"op": "new"}).status == 429
    assert world.http.post("/api/groups", {"op": "layout"}).status == 200
    while limiter.allow(device, ["post"])[0]:
        pass
    assert world.http.post("/api/groups", {"op": "layout"}).status == 200
    assert world.http.post("/api/groups", {"op": "new"}).status == 429


def test_history_and_workspaces(world):
    reply = world.http.get("/api/history?scope=box1/a&start=s&end=e&kinds=a,b&limit=5")
    assert reply.json()["cursor"] == "c"
    assert world.backend.calls[-1] == ("box1/a", "s", "e", ["a", "b"], 5)
    world.http.get("/api/history")
    assert world.backend.calls[-1] == (None, "", "", None, 200)
    assert world.http.get("/api/workspaces").json()["workspaces"][0]["id"] == "w"
    saved = world.http.post("/api/workspaces/x1", {"name": "N", "root": {"a": 1}, "expect_rev": 4})
    assert (saved.json()["id"], saved.json()["rev"], saved.json()["root"]) == ("x1", 5, {"a": 1})
    assert world.http.post("/api/workspaces/x1", {"name": "N"}).status == 400


def test_settings(world):
    schemas = world.http.get("/api/settings/schema").json()["schemas"]
    assert {"owner": "sample", "scope": "server", "schema": {"type": "object"}} in schemas
    assert world.http.get("/api/settings").json()["rev"] == 1
    reply = world.http.post("/api/settings", {"owner": "core", "values": {"a": 1}})
    assert reply.json() == {"rev": 2, "values": {"core": {"a": 1}}}
    world.server.booted.bus.drain()
    assert [(e.name, e.data) for e in world.events] == [
        ("settings.changed", {"owner": "core", "rev": 2})
    ]
    assert world.http.post("/api/settings", {"owner": "core"}).status == 400


def test_licence_is_public_and_the_source_is_not(world):
    stranger = web.HttpSession(world.server.url)
    reply = stranger.get("/about/licence")
    assert reply.status == 200 and reply.headers["content-type"].startswith("text/plain")
    assert b"GNU AFFERO GENERAL PUBLIC LICENSE" in reply.body
    assert stranger.get("/about/source.tar.gz").status != 200
    reply = world.server.session(role="viewer").get("/about/source.tar.gz")
    assert reply.status == 200 and reply.headers["content-type"] == "application/gzip"
    assert reply.headers["content-disposition"].startswith("attachment;")


def test_the_source_archive_holds_the_program_only_and_is_repeatable():
    data = about.archive()
    about.archive.cache_clear()
    assert about.archive() == data
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        members = tar.getmembers()
    names = [m.name for m in members]
    assert names == sorted(names)
    assert "orberad/web/routes/about.py" in names and "LICENSE" in names
    assert all(n.startswith("orberad/") or n in ("LICENSE", "README.md") for n in names)
    assert not any("__pycache__" in n or n.endswith(".pyc") or "/." in n for n in names)
    assert all(m.mtime == 0 and m.uid == 0 and not m.uname and m.isfile() for m in members)
