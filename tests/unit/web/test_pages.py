from __future__ import annotations

import gzip
import json
import logging
import re
from types import SimpleNamespace
from typing import Any

import pytest

from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.contrib import AssetBundle, Policy, Route, Theme
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor
from agentctl_core.web import pages
from agentctl_core.web.assets import AssetIndex
from agentctl_core.web.http import Request, Response

HOSTILE = "</script><!--<script> &"


class _Api:
    """Stands for the API routes: what the page embeds comes from them."""

    id = "test.api"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        answers = {
            "/api/session": lambda req: Response.json({"role": "owner", "csrf": "c"}),
            "/api/fleet": lambda req: {"cards": [{"title": HOSTILE}]},
        }
        for path, handler in answers.items():
            api.points.contribute("core.routes", Route("GET", path, handler, Policy(role="viewer")))


@pytest.fixture(scope="module")
def booted(tmp_path_factory: pytest.TempPathFactory):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path_factory.mktemp("home"))})
    paths.ensure()
    made = boot(
        [CorePoints(), _Api(), pages.Pages()], paths=paths, config=configuration.load(paths)
    )
    assert [entry.status for entry in made.report] == ["ok"] * 3
    return made


@pytest.fixture(scope="module")
def index(booted) -> AssetIndex:
    return AssetIndex.build(booted.points.items("core.assets"))


def request(booted, index, path: str = "/", headers=None, **params: str) -> Request:
    app = SimpleNamespace(
        assets=index, points=booted.points, version="9.9", log=logging.getLogger("test")
    )
    return Request(
        "GET",
        path,
        params,
        {},
        headers or {},
        b"",
        None,
        Actor("web", role="viewer"),
        None,
        "local",
        "127.0.0.1",
        "http://127.0.0.1:8790",
        app,
    )


def element_json(page: str, kind: str) -> Any:
    found = re.search(rf'<script type="{kind}"[^>]*>(.*?)</script>', page, re.S)
    assert found
    return json.loads(found[1])


def test_the_routes_and_their_policies(booted) -> None:
    routes = {
        r.path: r for r in booted.points.items("core.routes") if not r.path.startswith("/api")
    }
    assert {path: r.policy.role for path, r in routes.items()} == {
        "/": "viewer",
        "/app/{path...}": "viewer",
        "/login": "public",
        "/static/b/{build}/{path...}": "public",
        "/static/x/{owner}/{path...}": "public",
        "/static/{path...}": "public",
    }
    assert all(r.method == "GET" for r in routes.values())
    assert [t.id for t in booted.points.items("core.themes")] == ["light", "dark"]


def test_panel_states_are_checked(booted) -> None:
    listing = booted.points.get("core.panel_types", "list")
    chat = booted.points.get("core.panel_types", "chat")
    assert listing.check({}) == {}
    assert chat.check({"ref": None}) == {"ref": None}
    assert chat.check({"ref": "box1/a"}) == {"ref": "box1/a"}
    for check, state in ((listing.check, []), (chat.check, {}), (chat.check, {"ref": 3})):
        with pytest.raises(ValueError):
            check(state)


def test_the_shell_page(booted, index: AssetIndex) -> None:
    answer = pages.shell_page(request(booted, index, "/app/agents"))
    nonce = answer.headers["x-actl-nonce"]
    page = answer.body.decode()
    assert answer.status == 200
    assert answer.content_type.startswith("text/html")
    assert answer.headers["cache-control"] == "no-store"
    assert page.startswith("<!doctype html>")
    assert '<div id="app"></div>' in page
    assert "<noscript>" in page
    assert "viewport-fit=cover" in page
    assert 'name="color-scheme" content="light dark"' in page
    # every inline script carries the nonce; every other script has a source
    for tag, body in re.findall(r"<script([^>]*)>(.*?)</script>", page, re.S):
        assert f'nonce="{nonce}"' in tag if body else "src=" in tag
    assert not re.search(r"<style| style=| on[a-z]+=", page)
    at = f"/static/b/{index.build}/"
    assert f'src="{at}shell/theme.js"' in page
    assert f'<script type="module" src="{at}shell/main.js"></script>' in page
    assert f'rel="modulepreload" href="{at}kernel/store.js"' in page
    # the first screen's modules are preloaded beside the shell's, and marked as not the shell's
    assert f'rel="modulepreload" href="{at}agents/page.js" data-first' in page
    assert f'rel="modulepreload" href="{at}kernel/store.js">' in page
    assert page.count("agents/page.js") == 1
    assert f'href="{at}css/chat.css"' in page
    assert element_json(page, "importmap")["imports"]["@actl/sdk"] == f"{at}sdk/index.js"
    data = element_json(page, "application/json")
    assert data["session"] == {"role": "owner", "csrf": "c"}
    assert data["fleet"]["cards"][0]["title"] == HOSTILE
    assert data["plugins"] == []
    assert data["build"] == index.build
    assert HOSTILE not in page
    assert " " not in page
    again = pages.shell_page(request(booted, index, "/app/agents"))
    assert again.headers["x-actl-nonce"] != nonce


def test_a_missing_or_failing_session_route_leaves_the_page_to_ask(
    booted, index: AssetIndex
) -> None:
    req = request(booted, index, "/app/agents")
    assert pages._through_route(req, "/api/nothing") is None

    def broken(req: Request) -> None:
        raise RuntimeError("no")

    req.app.points = SimpleNamespace(
        get=lambda point, key: Route("GET", "/x", broken, Policy()),
    )
    assert pages._through_route(req, "/api/session") is None


def test_the_login_page_holds_no_session(booted, index: AssetIndex) -> None:
    page = pages.login_page(request(booted, index, "/login")).body.decode()
    data = element_json(page, "application/json")
    assert data == {"version": "9.9", "build": index.build}
    assert f"/static/b/{index.build}/login/main.js" in page
    assert "shell/main.js" not in page
    assert "csrf" not in page


def test_root_redirects_to_the_agents(booted, index: AssetIndex) -> None:
    answer = pages.home(request(booted, index))
    assert (answer.status, answer.headers["location"]) == (302, "/app/agents")


def test_caching_of_static_files(booted, index: AssetIndex) -> None:
    current = request(booted, index, "/x", build=index.build)
    current.params["path"] = "shell/main.js"
    good = pages.versioned_file(current)
    assert good.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert good.content_type.startswith("text/javascript")

    current.params["build"] = "0000000000"
    old = pages.versioned_file(current)
    assert (old.status, old.headers["cache-control"]) == (200, "no-cache")
    assert old.body == good.body

    plain = pages.plain_file(current)
    assert plain.headers["cache-control"] == "no-cache"
    assert plain.headers["etag"] == good.headers["etag"]


def test_gzip_and_revalidation(booted, index: AssetIndex) -> None:
    def fetch(**headers: str) -> Response:
        req = request(booted, index, headers=headers)
        req.params["path"] = "shell/main.js"
        return pages.plain_file(req)

    plain = fetch()
    packed = fetch(**{"accept-encoding": "br, gzip;q=0.8"})
    assert "content-encoding" not in plain.headers
    assert packed.headers["content-encoding"] == "gzip"
    assert gzip.decompress(packed.body) == plain.body
    assert packed.headers["vary"] == "Accept-Encoding"
    assert packed.headers["etag"] != plain.headers["etag"]
    assert "content-encoding" not in fetch(**{"accept-encoding": "gzip;q=0"}).headers
    cached = fetch(**{"if-none-match": plain.headers["etag"]})
    assert (cached.status, cached.body) == (304, b"")
    assert fetch(**{"if-none-match": '"other"'}).status == 200


@pytest.mark.parametrize(
    "path",
    ["../pages.py", "..%2fpages.py", "shell/../../pages.py", "x\x00", "shell\\main.js", "shell"],
)
def test_nothing_outside_the_files_is_served(booted, index: AssetIndex, path: str) -> None:
    req = request(booted, index)
    req.params["path"] = path
    assert pages.plain_file(req).status == 404


def plugin_page_index(booted, tmp_path) -> AssetIndex:
    for name in ("page.js", "adapter.js", "page.css"):
        (tmp_path / name).write_text("export function register() {}\n")
    bundles = [
        AssetBundle("xr-mic", str(tmp_path), ("adapter.js",), "xr.page"),
        AssetBundle("xr", str(tmp_path), ("page.js",), "xr.page", ("page.css",)),
        AssetBundle("other", str(tmp_path), ("adapter.js",), "app"),
    ]
    return AssetIndex.build([*booted.points.items("core.assets"), *bundles])


def test_a_plugins_own_page_is_a_document_of_its_surface(booted, tmp_path) -> None:
    index = plugin_page_index(booted, tmp_path)
    req = request(booted, index, "/x/xr/")
    answer = pages.document(req, "xr.page", "XR <now>", boot={"room": "a", "owner": "no"})
    body = answer.body.decode()
    assert answer.headers["x-actl-surface"] == "xr.page" and "<title>XR &lt;now&gt;</title>" in body
    own = index.url("page.js", "xr")
    assert re.findall(r'<script type="module" src="([^"]+)"', body) == [own]
    assert index.url("page.css", "xr") in body and 'rel="manifest"' not in body
    data = element_json(body, "application/json")
    assert data["owner"] == "xr" and data["room"] == "a"
    assert data["plugins"] == [index.url("adapter.js", "xr-mic")]
    assert data["session"]["role"] == "owner" and data["fleet"]["cards"]
    imports = element_json(body, "importmap")["imports"]
    assert set(imports) == {"@actl/sdk", "@plugin/xr", "@plugin/xr-mic"}
    assert '<div id="app"></div>' in body


def test_a_page_may_leave_out_session_and_fleet(booted, tmp_path) -> None:
    req = request(booted, plugin_page_index(booted, tmp_path), "/x/xr/")
    answer = pages.document(req, "xr.page", "XR", session=False, fleet=False)
    data = element_json(answer.body.decode(), "application/json")
    assert data["session"] is None and data["fleet"] is None


@pytest.mark.parametrize("surface", ["login", "nobody.page"])
def test_no_document_without_a_page_script(booted, tmp_path, surface) -> None:
    req = request(booted, plugin_page_index(booted, tmp_path), "/x/xr/")
    with pytest.raises(ValueError, match="no page script"):
        pages.document(req, surface, "x")


class _Looks:
    id = "test.looks"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        for theme in (
            Theme("round", "Round <one>", "css/tokens.css", kind="look", dark=("css/base.css",)),
            Theme("half", "Half", "css/base.css", kind="look", extra=("../nowhere.css",)),
            Theme("none", "None", "nowhere.css", kind="look", extra=("css/base.css",)),
            Theme("odd", "Odd", None, kind="look", extra=None, dark=(7,)),  # type: ignore[arg-type]
        ):
            api.points.contribute("core.themes", theme)


def test_looks_are_linked_switched_off_and_only_on_the_app(tmp_path) -> None:
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    paths.ensure()
    made = boot(
        [CorePoints(), _Api(), pages.Pages(), _Looks()],
        paths=paths,
        config=configuration.load(paths),
    )
    index = AssetIndex.build(made.points.items("core.assets"))
    page = pages.shell_page(request(made, index)).body.decode()
    links = re.findall(r"<link [^>]*data-look=[^>]*>", page)
    # the chosen one, switched on before the body, holds the first paint as the base's do
    assert all(' blocking="render" disabled>' in link for link in links)
    found = [
        tuple(re.search(rf'{name}="([^"]*)"', link) for name in ("data-look", "data-scheme"))
        for link in links
    ]
    # a look without its first file is left out; another file that is missing only goes itself
    assert [(look[1], scheme and scheme[1]) for look, scheme in found] == [
        ("round", None),
        ("round", "dark"),
        ("half", None),
    ]
    assert 'data-label="Round &lt;one&gt;"' in page
    assert '<html lang="en" data-theme="light" data-look="base">' in page
    # theme.js runs after the sheets, which it switches
    assert page.index('data-look="half"') < page.index("shell/theme.js")
    login = pages.login_page(request(made, index)).body.decode()
    assert "data-look" not in login
