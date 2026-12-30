import json

import pytest

from agentctl_core.kernel.api import Api
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import BootError, FrozenError, PointError
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Event


class Part:
    def __init__(self, ident, register=None, *, owner=None, requires=(), optional=()):
        self.id, self.owner = ident, owner or ident
        self.requires, self.optional = tuple(requires), tuple(optional)
        self._register = register
        self.api = None

    def register(self, api):
        self.api = api
        if self._register:
            self._register(api)


def start(*parts, config=None, **kwargs):
    return boot(
        parts, paths=Paths.from_env(), config=config or Config(), clock=FakeClock(), **kwargs
    )


def statuses(booted):
    return {e.id: (e.status, e.reason) for e in booted.report}


def fail(api):
    raise RuntimeError("broken")


def test_order_follows_requires_with_ties_in_list_order():
    seen = []
    parts = [
        Part(n, lambda api: seen.append(api.owner), requires=r)
        for n, r in [("c", ("b",)), ("x", ()), ("b", ("core",)), ("y", ())]
    ]
    start(*parts)
    assert seen == ["x", "b", "c", "y"]


@pytest.mark.parametrize("reverse", [False, True])
def test_extension_is_independent_of_list_order(reverse):
    ready = []

    def alpha(api):
        api.points.define("a.items", None, key="id")
        api.services.provide("a.svc", "the service", version="1.0")

    def beta(api):
        api.points.contribute("a.items", {"id": "from-b"})
        api.on_ready(lambda booted: ready.append(api.services.require("a.svc", ">=1")))

    parts = [Part("a", alpha), Part("b", beta, requires=("a",))]
    booted = start(*(parts[::-1] if reverse else parts))
    assert booted.points.items("a.items") == ({"id": "from-b"},)
    assert ready == ["the service"]
    assert all(e.status == "ok" for e in booted.report)


def test_a_plugin_failing_in_register_takes_its_dependants_only():
    registered = []
    booted = start(
        Part("core.main", lambda api: api.points.define("core.items", None), owner="core"),
        Part("a", fail),
        Part("b", registered.append, requires=("a",)),
        Part("c", registered.append, requires=("b",)),
        Part("d", registered.append, optional=("a",)),
    )
    assert statuses(booted) == {
        "core.main": ("ok", ""),
        "a": ("failed", "broken"),
        "b": ("skipped", "requires a, which failed"),
        "c": ("skipped", "requires b, which was skipped"),
        "d": ("ok", ""),
    }
    assert len(registered) == 1


def test_a_failure_while_applying_removes_everything_it_recorded():
    def bad(api):
        api.points.define("a.items", None)
        api.services.provide("a.svc", 1, version="1.0")
        api.bus.subscribe("*", pytest.fail)
        api.points.contribute("core.items", "wrong type")

    booted = start(
        Part("core.main", lambda api: api.points.define("core.items", int), owner="core"),
        Part("b", lambda api: api.points.contribute("a.items", 1), requires=("a",)),
        Part("a", bad),
    )
    assert statuses(booted)["a"][0] == "failed"
    assert statuses(booted)["b"] == ("skipped", "requires a, which failed")
    assert booted.points.defined() == ("core.items",)
    assert booted.services.get("a.svc") is None
    assert dict(booted.bus.stats) == {}


@pytest.mark.parametrize(
    "register",
    [fail, lambda api: api.points.contribute("core.absent", 1)],
    ids=["register", "apply"],
)
def test_a_failing_core_contributor_stops_the_boot(register):
    with pytest.raises(BootError, match=r"core\.main"):
        start(Part("core.main", register, owner="core"))


def test_contributions_to_undefined_points():
    def contribute(name):
        return lambda api: api.points.contribute(name, 1)

    booted = start(
        Part("other"),
        Part("opt", contribute("gone.items"), optional=("gone",)),
        Part("opt2", contribute("other.items"), optional=("other",)),
        Part("req", contribute("other.items"), requires=("other",)),
        Part("core-point", contribute("core.items"), optional=("core",)),
        Part("stranger", contribute("elsewhere.items")),
    )
    result = {ident: status for ident, (status, _) in statuses(booted).items()}
    assert result == {
        "other": "ok",
        "opt": "ok",
        "opt2": "ok",
        "req": "failed",
        "core-point": "failed",
        "stranger": "failed",
    }


def test_missing_requirements_and_cycles_are_skipped():
    booted = start(
        Part("a", requires=("b",)),
        Part("b", optional=("a",)),
        Part("c", requires=("a",)),
        Part("d", requires=("nobody",)),
        Part("e"),
    )
    result = statuses(booted)
    assert result["a"] == result["b"] == ("skipped", "part of a dependency cycle")
    assert result["c"] == ("skipped", "requires a, which was skipped")
    assert result["d"] == ("skipped", "requires nobody, which is not installed")
    assert result["e"] == ("ok", "")


def test_duplicate_ids():
    booted = start(Part("a"), Part("a"), Part("b", requires=("a",)))
    assert [(e.status, e.reason) for e in booted.report] == [
        ("ok", ""),
        ("failed", "duplicate id"),
        ("ok", ""),
    ]
    with pytest.raises(BootError):
        start(Part("core.x", owner="core"), Part("core.x", owner="core"))


def test_services_and_publish_wait_for_the_end_of_boot():
    def early(api):
        api.services.get("x")

    def noisy(api):
        api.bus.publish(Event(name="a.b"))

    booted = start(Part("a", early), Part("b", noisy))
    assert "only after boot" in statuses(booted)["a"][1]
    assert statuses(booted)["b"][0] == "failed"
    with pytest.raises(BootError):
        start(Part("core.a", early, owner="core"))


def test_subscriptions_start_after_the_freeze():
    bus, got, cancelled = Bus(), [], []

    def register(api):
        api.bus.subscribe("*", got.append)
        api.bus.subscribe("*", cancelled.append)()
        bus.publish(Event(name="a.before"))
        api.on_ready(lambda booted: api.bus.publish(Event(name="a.after")))

    part = Part("a", register)
    booted = start(part, bus=bus)
    assert booted.bus is bus and bus.drain()
    assert [e.name for e in got] == ["a.after"] and cancelled == []
    part.api.bus.subscribe("a.*", got.append)()
    for change in (
        lambda: part.api.points.define("a.x", None),
        lambda: part.api.points.contribute("a.x", 1),
        lambda: part.api.services.provide("a.x", 1, version="1.0"),
        lambda: part.api.on_ready(print),
    ):
        with pytest.raises(FrozenError):
            change()
    with pytest.raises(PointError):
        booted.points.define("a.x", None, owner="a")
    bus.close()


def test_on_ready_receives_what_boot_returns():
    seen = []
    booted = start(Part("a", lambda api: api.on_ready(seen.append)))
    assert seen == [booted] and isinstance(seen[0], Booted)
    assert Api.on_ready.__annotations__["fn"] == "Callable[[Booted], None]"


def test_on_ready_failures_are_reported():
    def register(api):
        api.on_ready(lambda booted: 1 / 0)

    booted = start(Part("a", register), Part("b"))
    assert statuses(booted)["a"] == ("failed", "on_ready: division by zero")
    assert statuses(booted)["b"] == ("ok", "")
    with pytest.raises(BootError):
        start(Part("core.a", register, owner="core"))


def test_what_an_api_offers():
    paths = Paths.from_env()
    paths.ensure()
    (paths.state_dir / "settings.json").write_text(
        json.dumps({"v": 1, "rev": 1, "items": {"a": {"deep": {"y": 2}}}})
    )
    core = Part("core.main", owner="core")
    plugin = Part("a")
    start(core, plugin, config=Config({"plugins": {"a": {"deep": {"x": 1, "y": 1}}}}))
    api = plugin.api
    assert (api.owner, api.contributor, api.log.name) == ("a", "a", "actl.a")
    assert api.actor.surface == "plugin:a" and core.api.actor.surface == "core"
    assert api.settings.get("deep") == {"x": 1, "y": 2}
    assert core.api.settings.get("agents.default_kind") == "claude"
    assert api.store("data").path == paths.plugin_state_dir / "a" / "data.json"
    with pytest.raises(ValueError):
        api.store("../x")
    assert api.journal().directory == paths.journal_dir
