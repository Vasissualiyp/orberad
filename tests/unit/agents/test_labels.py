"""Who started an agent and what an agent may put on what it starts (contract 8.4)."""

from dataclasses import replace

import pytest

from agentctl_core.agents import rails
from agentctl_core.kernel import plugincode
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor, Agent, StartSpec

AGENT = Actor("mcp", agent="box1/claude-parent")
UNKNOWN = Actor("cli", agent="unknown")


@pytest.fixture(autouse=True)
def installed(monkeypatch):
    monkeypatch.setattr(plugincode, "_installed", {"planner", "concierge", "concierge-escalate"})


def spec(actor, **labels) -> StartSpec:
    return StartSpec("fake", "/tmp", actor, **labels)


def refused(found: StartSpec) -> None:
    with pytest.raises(Refused) as caught:
        rails.check_labels(found)
    assert caught.value.code == "inside_agent"


def plugin_code(package: str, found: StartSpec) -> None:
    """check_labels called from a module of the package `package`."""
    names = {"__name__": f"{package}.start", "check": rails.check_labels, "spec": found}
    exec("check(spec)", names)


@pytest.mark.parametrize("actor", [AGENT, UNKNOWN])
def test_an_agent_sets_no_refs_and_only_core_origins(actor) -> None:
    for labels in ({"refs": {"planner": "task/t1"}}, {"refs": {"ticket": "7"}}):
        refused(spec(actor, **labels))
    for origin in ("planner", "discovered", "runner"):
        refused(spec(actor, origin=origin))
    for origin in ("user", "mcp", "web", "handoff", "duplicate"):
        rails.check_labels(spec(actor, origin=origin))


@pytest.mark.parametrize("actor", [Actor("cli", human=True), Actor("web", human=True)])
def test_who_is_no_agent_labels_as_before(actor) -> None:
    rails.check_labels(spec(actor, origin="planner", refs={"planner": "task/t1"}))


def test_a_plugin_acting_for_an_agent_keeps_its_own_namespace() -> None:
    surface = Actor("plugin:runner", agent="box1/claude-parent")
    own = {"runner_run": "r1", "ticket": "7"}
    rails.check_labels(spec(surface, origin="runner", refs=own))
    refused(spec(surface, origin="runner", refs={"planner": "task/t1"}))
    refused(spec(surface, origin="planner"))


def test_a_plugin_is_told_by_its_package_among_the_callers() -> None:
    mine = spec(AGENT, origin="templates", refs={"templates": "t-1"})
    plugin_code("actl_templates", mine)
    refused(mine)  # nothing of it stays
    plan = spec(AGENT, refs={"concierge_plan": "p"})
    plugin_code("actl_concierge", plan)
    # the longer namespace is the other plugin's
    with pytest.raises(Refused):
        plugin_code("actl_concierge", spec(AGENT, refs={"concierge_escalate": "e"}))


@pytest.mark.parametrize(
    "actor,expected",
    [
        (Actor("web", human=True, device="d1", via="click"), "person"),
        (Actor("web", human=True, via="node:box2"), "cli"),
        (Actor("plugin:runner", via="node:box2"), "cli"),
        (Actor("plugin:runner", agent="box2/claude-parent", via="node:box2"), "agent"),
        (Actor("web", human=True), "unknown"),
        (Actor("web"), "unknown"),
        (Actor("cli", human=True), "cli"),
        (AGENT, "agent"),
        (UNKNOWN, "unknown"),
        (Actor("plugin:runner", agent="box1/claude-parent"), "plugin:runner"),
        (Actor("core", human=True), "unknown"),
    ],
)
def test_started_by(actor, expected) -> None:
    assert rails.started_by(actor) == expected


@pytest.mark.parametrize("action", ["kill", "delete", "name"])
def test_an_unknown_agent_matches_no_unknown_spawner(action) -> None:
    record = Agent(
        key="fake-abc",
        host="box1",
        kind="fake",
        state="dead" if action == "delete" else "idle",
        state_since="t1",
        spawned_by="unknown",
    )
    for actor in (UNKNOWN, replace(UNKNOWN, surface="mcp")):
        with pytest.raises(Refused) as caught:
            rails.check(actor, action, record)
        assert caught.value.code == "inside_agent"
