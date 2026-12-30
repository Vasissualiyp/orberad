import pytest

from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import (
    CORE_POINTS,
    McpTool,
    Policy,
    Route,
    SseEvent,
    TimelineKind,
)
from agentctl_core.kernel.corepoints import CorePoints, define_core_points
from agentctl_core.kernel.errors import PointError
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.points import Points


@pytest.fixture
def points():
    points = Points()
    define_core_points(points)
    return points


def test_booting_defines_every_core_point():
    booted = boot([CorePoints()], paths=Paths.from_env(), config=Config())
    assert booted.points.defined() == tuple(name for name, _, _ in CORE_POINTS)


def route(path):
    return Route("GET", path, print, Policy())


def test_plugin_routes_stay_under_their_prefix(points):
    points.contribute("core.routes", route("/api/x/sample/a"), owner="sample")
    points.contribute("core.routes", route("/x/sample/page"), owner="sample")
    points.contribute("core.routes", route("/api/sessions"), owner="core")
    for bad in ["/api/x/other/a", "/api/sample", "/x/sample", "/api/x/sample/../../new"]:
        with pytest.raises(PointError):
            points.contribute("core.routes", route(bad), owner="sample")


def test_an_own_rate_needs_a_category_of_its_own(points):
    def own(rate):
        return Route("POST", f"/api/x/sample/{rate}", print, Policy(rate=rate, own_rate=True))

    points.contribute("core.routes", own("seen"), owner="sample")
    for owner in ("sample", "core"):
        for rate in (None, "post"):
            with pytest.raises(PointError, match="own_rate"):
                points.contribute("core.routes", own(rate), owner=owner)


@pytest.mark.parametrize(
    ("point", "good", "bad"),
    [
        (
            "core.mcp_tools",
            McpTool("sample_do", {}, print),
            McpTool("fleet_do", {}, print),
        ),
        (
            "core.timeline_kinds",
            TimelineKind("x.sample.thing", {}),
            TimelineKind("x.other.thing", {}),
        ),
        ("core.sse_events", SseEvent("sample.ping"), SseEvent("agent.ping")),
    ],
)
def test_plugin_names(points, point, good, bad):
    points.contribute(point, good, owner="sample")
    with pytest.raises(PointError, match="must start with"):
        points.contribute(point, bad, owner="sample")
    points.contribute(point, bad, owner="core")


class Login:
    id, label, kind, needs, settings = "pw", "Password", "code", frozenset(), {}

    def available(self, ctx): ...
    def begin(self, ctx, body): ...
    def verify(self, ctx, body): ...
    def enrol(self, ctx, body): ...
    def forget(self, subject): ...


def test_protocol_points(points):
    points.contribute("core.login_providers", Login(), owner="sample")
    assert points.get("core.login_providers", "pw")
    with pytest.raises(PointError, match=r"lacks .*launch"):
        points.contribute("core.harnesses", Login(), owner="sample")

    class Half(Login):
        id = "half"
        verify = None

    with pytest.raises(PointError, match="lacks verify"):
        points.contribute("core.login_providers", Half(), owner="sample")
