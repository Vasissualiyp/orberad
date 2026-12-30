"""Browser features per surface: AssetBundle.permissions, the page and the security headers."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.kernel.contrib import BROWSER_FEATURES, AssetBundle
from agentctl_core.kernel.corepoints import define_core_points
from agentctl_core.kernel.errors import PointError
from agentctl_core.kernel.points import Points
from agentctl_core.model.types import Actor
from agentctl_core.testing.web import exchange, fake_context
from agentctl_core.web import pages
from agentctl_core.web.assets import AssetIndex
from agentctl_core.web.http import Request, Response
from agentctl_core.web.pipeline import headers

ALWAYS = "payment=(), publickey-credentials-get=(self), publickey-credentials-create=(self)"


def _policy(answer: Response) -> dict[str, str]:
    value = answer.headers["permissions-policy"]
    return dict(part.split("=", 1) for part in value.split(", "))


def _index(tmp_path: Path) -> AssetIndex:
    (tmp_path / "page.js").write_text("export function register() {}\n")
    bundles = [
        AssetBundle("core", str(tmp_path), ("page.js",), "app"),
        AssetBundle("voice", str(tmp_path), ("page.js",), "app", permissions=("microphone",)),
        AssetBundle("xr", str(tmp_path), ("page.js",), "xr.page", permissions=("camera",)),
        AssetBundle(
            "xr-mic",
            str(tmp_path),
            ("page.js",),
            "xr.page",
            permissions=("xr-spatial-tracking", "camera", "microphone"),
        ),
    ]
    return AssetIndex.build(bundles)


def _stage(index: AssetIndex, answer: Response, path: str = "/x/xr/") -> Response:
    headers.stage(exchange(path=path, context=fake_context(assets=index)), answer)
    return answer


def test_every_feature_is_denied_by_default() -> None:
    answer = Response()
    headers.stage(exchange(), answer)
    policy = _policy(answer)
    assert all(policy[name] == "()" for name in BROWSER_FEATURES)
    assert answer.headers["permissions-policy"].endswith(ALWAYS)
    assert headers.permissions() == headers.PERMISSIONS == answer.headers["permissions-policy"]


def test_the_csp_lets_pages_play_their_own_and_recorded_media() -> None:
    answer = Response()
    headers.stage(exchange(), answer)
    assert "; media-src 'self' blob:; " in answer.headers["content-security-policy"]


def test_a_surface_gets_exactly_what_its_bundles_ask_for(tmp_path: Path) -> None:
    index = _index(tmp_path)
    assert index.permissions("app") == ("microphone",)
    assert index.permissions("xr.page") == ("camera", "xr-spatial-tracking", "microphone")
    assert index.permissions("login") == ()
    xr = _policy(_stage(index, Response(headers={headers.SURFACE: "xr.page"})))
    assert {k for k, v in xr.items() if v == "(self)"} == {
        "camera",
        "microphone",
        "xr-spatial-tracking",
        "publickey-credentials-get",
        "publickey-credentials-create",
    }
    assert xr["geolocation"] == "()" and xr["payment"] == "()"
    app = _policy(_stage(index, Response(headers={headers.SURFACE: "app"}), "/app/agents"))
    assert app["microphone"] == "(self)" and app["camera"] == "()"


def test_the_surface_marker_is_not_sent_and_alone_allows_nothing(tmp_path: Path) -> None:
    index = _index(tmp_path)
    answer = _stage(index, Response(headers={headers.SURFACE: "nothing-asks"}))
    assert headers.SURFACE not in answer.headers
    assert all(_policy(answer)[name] == "()" for name in BROWSER_FEATURES)
    # without assets (an early refusal) nothing is allowed either
    bare = Response(headers={headers.SURFACE: "xr.page"})
    headers.stage(exchange(context=SimpleNamespace()), bare)
    assert _policy(bare)["camera"] == "()"


def test_a_page_names_its_surface(tmp_path: Path) -> None:
    index = _index(tmp_path)
    app = SimpleNamespace(assets=index, points=Points(), version="9.9", log=logging.getLogger())
    req = Request(
        "GET",
        "/login",
        {},
        {},
        {},
        b"",
        None,
        Actor("web", role="viewer"),
        None,
        "local",
        "127.0.0.1",
        "http://127.0.0.1:8790",
        app,  # type: ignore[arg-type]
    )
    answer = pages.login_page(req)
    assert answer.headers[headers.SURFACE] == "login"


@pytest.fixture
def points() -> Points:
    found = Points()
    define_core_points(found)
    return found


def test_unknown_features_are_refused(points: Points) -> None:
    for owner in ("core", "voice"):
        bundle = AssetBundle(owner, "/nowhere", permissions=("microphone", "payment"))
        with pytest.raises(PointError, match="payment"):
            points.contribute("core.assets", bundle, owner=owner)
    star = AssetBundle("voice", "/nowhere", permissions=("camera=*",))
    with pytest.raises(PointError):
        points.contribute("core.assets", star, owner="voice")


def test_a_plugin_asks_for_nothing_on_the_login_page(points: Points) -> None:
    bundle = AssetBundle("voice", "/nowhere", surface="login", permissions=("microphone",))
    with pytest.raises(PointError, match="login"):
        points.contribute("core.assets", bundle, owner="voice")
    points.contribute(
        "core.assets", AssetBundle("voice", "/nowhere", surface="login"), owner="voice"
    )
    points.contribute(
        "core.assets", AssetBundle("voice", "/nowhere", permissions=BROWSER_FEATURES), owner="voice"
    )
