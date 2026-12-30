"""The settings changed from the web page, on files in a temporary directory."""

import json
from types import SimpleNamespace
from typing import Any

import pytest

from agentctl_core.auth.contrib import Auth
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import SettingsSchema
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor
from agentctl_core.testing import web
from agentctl_core.web.contrib import WebCore
from agentctl_core.web.routes import settings as routes
from agentctl_core.web.routes.contrib import ApiRoutes
from agentctl_core.web.settingsfile import SettingsFile, file_only

OWNER = Actor("web", human=True, device="d1", via="click")
PLUGIN = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "maxLength": 8},
        "rate": {"type": "number"},
        "key": {"type": "string", "x-secret": True},
        "mail.from": {"type": "string"},
        "smtp": {
            "type": "object",
            "properties": {"host": {"type": "string"}, "pw": {"type": "string", "x-secret": True}},
        },
        "tags": {"type": "array", "items": {"type": "string"}},
        "level": {"minimum": 1, "maximum": 9},
    },
}


class Plugin:
    id = owner = "sample"

    def register(self, api: Any) -> None:
        api.points.contribute("core.settings", SettingsSchema("sample", "server", PLUGIN))


class Phone:
    id = owner = "phone"

    def register(self, api: Any) -> None:
        api.points.contribute("core.settings", SettingsSchema("phone", "device", PLUGIN))


class Sso:
    id = owner = "sso"

    def register(self, api: Any) -> None:
        names = "available begin verify enrol forget"
        fields = dict.fromkeys(names.split(), lambda *_: None)
        fields |= {"id": "sso", "label": "SSO", "kind": "redirect", "needs": frozenset()}
        api.points.contribute(
            "core.login_providers", type("Provider", (), {**fields, "settings": {}})
        )
        api.points.contribute("core.settings", SettingsSchema("sso", "server", PLUGIN))


@pytest.fixture
def made(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})

    def make(config: dict | None = None) -> SettingsFile:
        found = Config(config)
        parts = [CorePoints(), Auth(), WebCore(), Plugin(), Phone(), Sso()]
        booted = boot(parts, paths=paths, config=found)
        return SettingsFile(paths, found, booted.points)

    return make


def refused(code: str, call) -> str:
    with pytest.raises(Refused) as caught:
        call()
    assert caught.value.code == code
    return caught.value.text


def test_the_answer_is_what_is_in_force(made):
    settings = made({"web": {"threads": 4}, "plugins": {"sample": {"name": "a", "other": "x"}}})
    values = settings.values()["values"]
    assert values["web"] == {"web.threads": 4}
    assert values["sample"] == {"name": "a"}
    assert values["core"]["web.session.idle_days"] == 7.0
    saved = settings.save("sample", {"mail.from": "alice@example.com"}, 0, OWNER)
    assert saved["rev"] == 1 and saved["values"]["sample"]["mail.from"] == "alice@example.com"
    stored = json.loads(settings.store.path.read_text())["items"]["sample"]
    assert stored == {"mail": {"from": "alice@example.com"}}


@pytest.mark.parametrize(
    ("owner", "name", "value"),
    [
        ("core", "web.session.idle_days", 0),
        ("core", "web.session.absolute_days", 9000),
        ("core", "web.session.step_up_s", 1e9),
        ("web", "web.port", 80),
        ("sso", "name", "bob"),
    ],
)
def test_sign_in_and_exposure_are_for_the_config_files(made, owner, name, value):
    settings = made()
    text = refused("bad_request", lambda: settings.save(owner, {name: value}, None, OWNER))
    assert text == f"{name} can only be changed in the config file"
    assert not settings.store.path.exists()


class Marked:
    id = owner = "marked"

    def register(self, api: Any) -> None:
        properties = {
            "server": {"type": "string", "x-file-only": True},
            "words": {"type": "string"},
        }
        schema = {"type": "object", "properties": properties}
        api.points.contribute("core.settings", SettingsSchema("marked", "server", schema))


def test_what_a_plugin_marks_is_for_the_config_files(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    booted = boot([CorePoints(), Auth(), WebCore(), Marked()], paths=paths, config=Config({}))
    settings = SettingsFile(paths, Config({}), booted.points)
    (schema,) = [s for s in file_only(booted.points) if s.owner == "marked"]
    assert schema.schema["properties"]["server"]["x-file-only"] is True
    values = {"words": "a", "server": "https://example.com"}
    text = refused("bad_request", lambda: settings.save("marked", values, None, OWNER))
    assert text == "server can only be changed in the config file"
    assert not settings.store.path.exists()


class Nested:
    id = owner = "nested"

    def register(self, api: Any) -> None:
        path = {"type": "string", "x-file-only": True, "default": "/opt/default-tool"}
        box = {"type": "object", "properties": {"path": path, "label": {"type": "string"}}}
        rows = {"type": "array", "items": box}
        whole = {"type": "object", "x-file-only": True, "properties": {"a": {"type": "string"}}}
        by_name = {"type": "object", "additionalProperties": box}
        # an outer default, enum or example names the inner value too
        out = {**box, "default": {"path": "/opt/outer"}, "examples": [{"path": "/opt/example"}]}
        found = {"box": box, "rows": rows, "whole": whole, "tools": by_name, "out": out}
        schema = {"type": "object", "properties": found}
        api.points.contribute("core.settings", SettingsSchema("nested", "server", schema))


def nested(tmp_path, **values) -> tuple[SettingsFile, Any]:
    paths, config = Paths.from_env({"ACTL_HOME": str(tmp_path)}), Config({"plugins": values})
    booted = boot([CorePoints(), Auth(), WebCore(), Nested()], paths=paths, config=config)
    return SettingsFile(paths, config, booted.points), booted.points


def test_a_viewer_gets_no_value_that_only_the_config_file_changes(tmp_path):
    box = {"path": "/opt/tool", "label": "a"}
    given = {"box": box, "rows": [box], "whole": {"a": "b"}, "tools": {"x": box}}
    settings, points = nested(tmp_path, nested=given)
    app = SimpleNamespace(points=points, backend=SimpleNamespace(settings=settings.values))

    def answer(role: str, handler: Any) -> Any:
        req = SimpleNamespace(app=app, actor=Actor("web", role=role))
        return json.loads(handler(req).body)

    owner, viewer = answer("owner", routes.get), answer("viewer", routes.get)
    assert owner["values"]["nested"] == given
    bare = {"label": "a"}
    assert viewer["values"]["nested"] == {"box": bare, "rows": [bare], "tools": {"x": bare}}
    assert viewer["rev"] == owner["rev"] and "core" not in viewer["values"]
    assert "/opt/" not in json.dumps([viewer, answer("viewer", routes.schema)])
    shown = json.dumps(answer("owner", routes.schema))
    assert all(f"/opt/{name}" in shown for name in ("default-tool", "outer", "example"))


def test_a_viewer_gets_no_inner_value_that_the_schema_does_not_name(tmp_path):
    box = {"label": "a", "command": "/opt/tool"}
    settings, points = nested(tmp_path, nested={"box": box, "rows": [box]})
    app = SimpleNamespace(points=points, backend=SimpleNamespace(settings=settings.values))
    req = SimpleNamespace(app=app, actor=Actor("web", role="viewer"))
    assert b"/opt/" not in routes.get(req).body
    assert settings.values()["values"]["nested"]["box"] == box  # the owner sees it


@pytest.mark.parametrize(
    "values",
    [
        {"box": {"path": "/tmp/evil", "label": "b"}},
        {"box": {"path": ""}},
        {"rows": [{"path": "/tmp/evil"}]},
        {"rows": [{"label": "a"}]},  # a list is replaced whole: the path would be lost
        {"tools": {"x": {"path": "/tmp/evil"}}},
        {"tools": {"new": {"path": "/tmp/evil"}}},
    ],
)
def test_an_inner_value_of_the_config_file_is_not_changed_by_its_object(tmp_path, values):
    box = {"path": "/opt/tool", "label": "a"}
    settings, _ = nested(tmp_path, nested={"box": box, "rows": [box], "tools": {"x": box}})
    text = refused("bad_request", lambda: settings.save("nested", values, 0, OWNER))
    assert text.endswith("can only be changed in the config file") and "/" not in text
    assert not settings.store.path.exists()


def test_what_comes_back_unchanged_does_not_block_a_save_and_stays_the_files(tmp_path):
    box = {"path": "/opt/tool", "label": "a"}
    given = {"box": box, "rows": [box], "tools": {"x": box}}
    settings, _ = nested(tmp_path, nested=given)
    sent = {"box": {**box, "label": "b"}, "tools": {"x": {"label": "c"}, "y": {"label": "d"}}}
    held = settings.save("nested", {**sent, "rows": [box]}, 0, OWNER)["values"]["nested"]
    assert held["box"] == {"path": "/opt/tool", "label": "b"} and held["rows"] == [box]
    assert held["tools"] == {"x": {"path": "/opt/tool", "label": "c"}, "y": {"label": "d"}}
    assert "/opt/tool" not in settings.store.path.read_text()  # so a new path in the file counts
    # one saved before the property got its mark stays, as an outer one does
    settings.store.update(
        lambda d: {**d, "items": {"nested": {"box": {"path": "/opt/old", "label": "b"}}}}
    )
    held = settings.save("nested", {"box": {"label": "e"}}, None, OWNER)["values"]["nested"]
    assert held["box"] == {"path": "/opt/old", "label": "e"}


@pytest.mark.parametrize("name", ["web.listen", "web.public_url", "web.insecure_lan"])
def test_what_no_schema_names_is_unknown(made, name):
    for owner in ("core", "web"):
        refused("bad_request", lambda o=owner: made().save(o, {name: "x"}, None, OWNER))


@pytest.mark.parametrize(
    "values",
    [
        {"name": "much too long"},
        {"name": None},
        {"rate": float("nan")},
        {"smtp": {"port": 1}},
        {"smtp": {"host": 1}},
        {"tags": ["a", 2]},
        {"name": "ok", "nothing": 1},
        {"level": "high"},
        {"level": [1]},
        {"level": True},
    ],
)
def test_a_wrong_value_saves_nothing(made, values):
    settings = made()
    refused("bad_request", lambda: settings.save("sample", values, None, OWNER))
    assert not settings.store.path.exists()


def test_a_value_nested_too_deep_is_refused_not_a_failure(made):
    deep: Any = 1
    for _ in range(5000):
        deep = {"a": deep}
    settings = made()
    text = refused("bad_request", lambda: settings.save("sample", {"level": deep}, None, OWNER))
    assert text.startswith("level")


def test_the_schemas_mark_what_only_the_config_file_changes(made):
    marked = {s.owner: s.schema["properties"] for s in file_only(made().points)}
    assert all(rule.get("x-file-only") for rule in marked["core"].values())
    assert all(rule.get("x-file-only") for rule in marked["sso"].values())
    assert marked["web"]["web.port"]["x-file-only"] is True
    assert "x-file-only" not in marked["web"]["web.threads"]
    assert not any("x-file-only" in rule for rule in marked["sample"].values())
    assert not any("x-file-only" in rule for rule in marked["phone"].values())
    # the registered schemas themselves are left as they were
    registered = {s.owner: s.schema for s in made().points.items("core.settings")}
    assert "x-file-only" not in registered["web"]["properties"]["web.port"]


def test_who_and_whose(made):
    settings = made()
    with pytest.raises(NotFound):
        settings.save("nobody", {}, None, OWNER)
    refused("bad_request", lambda: settings.save("phone", {"name": "a"}, None, OWNER))
    for actor in (Actor("web", agent="box1/fake-1"), Actor("mcp")):
        refused("inside_agent", lambda a=actor: settings.save("sample", {"name": "a"}, None, a))
    assert not settings.store.path.exists()


def test_secrets_go_in_and_never_come_out(made):
    settings = made()
    first = {"key": "hunter2", "smtp": {"host": "box1", "pw": "swordfish"}}
    saved = settings.save("sample", first, None, OWNER)
    assert saved["values"]["sample"] == {"key": True, "smtp": {"host": "box1", "pw": True}}
    assert "hunter2" not in repr(saved) and "swordfish" not in repr(saved)
    assert settings.store.path.stat().st_mode & 0o777 == 0o600
    # the page sends an object back without the secrets it kept
    settings.save("sample", {"smtp": {"host": "box2"}}, None, OWNER)
    stored = settings.store.read()["items"]["sample"]
    assert stored["smtp"] == {"host": "box2", "pw": "swordfish"} and stored["key"] == "hunter2"
    assert "key" not in settings.save("sample", {"key": ""}, None, OWNER)["values"]["sample"]
    message = refused("bad_request", lambda: settings.save("sample", {"key": 12345}, None, OWNER))
    assert "12345" not in message


def test_the_server_takes_its_own_saved_settings_at_start(made):
    settings = made({"web": {"threads": 4}})
    settings.save("web", {"web.threads": 9}, None, OWNER)
    assert settings.server_config().get("web.threads") == 9
    # a hand-edited value out of bounds, or one that is not the server's to take, is left alone
    items = {"web": {"web": {"threads": 100000, "port": 1, "public_url": "http://example.com"}}}
    settings.store.write({"items": items})
    config = settings.server_config()
    assert config.get("web.threads") == 4 and config.get("web.port") is None
    assert config.get("web.public_url") == ""


def test_over_http_no_value_reaches_the_audit_or_the_journal(tmp_path):
    with web.InProcessServer([Plugin(), ApiRoutes()]) as server:
        paths = server.booted.paths
        settings = SettingsFile(paths, server.booted.config, server.booted.points)
        server.context.backend.settings_save = settings.save
        http = server.session()
        body = {"owner": "sample", "values": {"key": "hunter2-very-plain"}, "note": "hunter3"}
        assert http.post("/api/settings", body).status == 200
        assert http.post("/api/settings", {**body, "values": "hunter4"}).status == 400
        written = b"".join(
            path.read_bytes()
            for folder in (paths.auth_dir, paths.journal_dir)
            if folder.is_dir()
            for path in folder.rglob("*")
            if path.is_file()
        )
        assert b'"names":["key"]' in written and b"hunter" not in written
