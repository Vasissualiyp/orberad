from pathlib import Path

import pytest

from agentctl_core.agents import rails
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor, Agent

HUMAN = Actor("cli", human=True)
AGENT = Actor("mcp", agent="box1/claude-parent")
PROGRAM = Actor("core")
VIEWER = Actor("web", human=True, role="viewer")


def rec(**fields) -> Agent:
    return Agent(key="claude-abc", host="box1", kind="claude", state_since="t1", **fields)


def refused(actor, action, record, expect_since=None) -> Refused:
    with pytest.raises(Refused) as caught:
        rails.check(actor, action, record, expect_since)
    return caught.value


@pytest.mark.parametrize("actor", [HUMAN, AGENT, PROGRAM, VIEWER])
def test_everyone_reads_even_a_dead_subagent(actor) -> None:
    rails.check(actor, "read", rec(state="dead", parent="claude-p"))


@pytest.mark.parametrize("actor", [HUMAN, AGENT, PROGRAM])
@pytest.mark.parametrize("action", ["start", "send", "mark", "seen", "pin", "label", "name"])
def test_owner_actions(actor, action) -> None:
    record = rec(spawned_by=AGENT.agent)  # an agent names only its own agents
    rails.check(actor, action, None if action == "start" else record)


def test_an_agent_names_only_itself_and_agents_it_started() -> None:
    rails.check(Actor("cli", agent="box1/claude-abc"), "name", rec())
    rails.check(AGENT, "name", rec(spawned_by=AGENT.agent))
    for actor in (AGENT, Actor("cli", agent="unknown")):
        assert refused(actor, "name", rec()).code == "inside_agent"
    rails.check(HUMAN, "name", rec())


@pytest.mark.parametrize("action", sorted(rails.ACTIONS - {"read"}))
def test_a_viewer_only_reads(action) -> None:
    assert refused(VIEWER, action, rec()).code == "viewer"


@pytest.mark.parametrize("action", ["send_force", "answer"])
def test_human_only_actions(action) -> None:
    rails.check(HUMAN, action, rec(), "t1")
    assert refused(AGENT, action, rec(), "t1").code == "inside_agent"
    assert refused(PROGRAM, action, rec(), "t1").code == "human_only"


def test_kill_by_a_person_or_the_spawning_agent_only() -> None:
    started = rec(spawned_by="box1/claude-parent")
    rails.check(HUMAN, "kill", started)
    rails.check(AGENT, "kill", started)
    assert refused(Actor("mcp", agent="box1/claude-other"), "kill", started).code == "inside_agent"
    assert refused(AGENT, "kill", rec()).code == "inside_agent"
    assert refused(PROGRAM, "kill", rec()).code == "human_only"


def test_delete_by_a_person_or_the_spawning_agent_of_a_dead_record() -> None:
    dead = rec(state="dead", spawned_by="box1/claude-parent")
    rails.check(HUMAN, "delete", dead)
    rails.check(AGENT, "delete", dead)
    for actor in (Actor("mcp", agent="box1/claude-other"), Actor("cli", agent="unknown")):
        assert refused(actor, "delete", dead).code == "inside_agent"
    assert refused(PROGRAM, "delete", dead).code == "human_only"
    assert refused(VIEWER, "delete", dead).code == "viewer"
    for actor in (HUMAN, AGENT):
        assert refused(actor, "delete", rec(spawned_by="box1/claude-parent")).code == "alive"
    assert refused(HUMAN, "delete", rec(state="dead", parent="claude-p")).code == "subagent"


@pytest.mark.parametrize("action", ["upload", "continue"])
def test_upload_and_continue(action) -> None:
    rails.check(AGENT, action, rec())
    assert refused(HUMAN, action, rec(state="dead")).code == "dead"
    assert refused(HUMAN, action, rec(parent="claude-p")).code == "subagent"


def test_an_agent_publishes_into_its_own_outbox_only() -> None:
    rails.check(HUMAN, "outbox_publish", rec())
    rails.check(Actor("cli", agent="box1/claude-abc"), "outbox_publish", rec())
    for actor in (AGENT, Actor("cli", agent="unknown")):
        assert refused(actor, "outbox_publish", rec()).code == "inside_agent"
    assert refused(PROGRAM, "outbox_publish", rec()).code == "human_only"


@pytest.mark.parametrize("action", ["send", "send_force", "answer", "kill", "model", "handoff"])
def test_a_discovered_record_is_only_looked_at(action) -> None:
    found = rec(origin="discovered")
    assert refused(HUMAN, action, found, "t1").code == "unsupported"
    rails.check(HUMAN, "read", found)


def test_two_unknown_agents_are_not_the_same_agent() -> None:
    stranger = Actor("cli", agent="unknown")
    assert refused(stranger, "kill", rec(spawned_by="unknown")).code == "inside_agent"


def test_a_plugin_surface_is_never_human() -> None:
    plugin = Actor("plugin:sample", human=True)
    assert refused(plugin, "send_force", rec()).code == "human_only"
    assert refused(plugin, "kill", rec()).code == "human_only"
    rails.check(plugin, "send", rec())


def test_unknown_action_comes_first() -> None:
    assert refused(VIEWER, "fly", rec()).code == "bad_request"


def test_viewer_is_told_before_human() -> None:
    assert refused(Actor("web", role="viewer"), "answer", rec()).code == "viewer"


def test_human_is_told_before_stale() -> None:
    assert refused(AGENT, "send_force", rec(), "old").code == "inside_agent"


def test_stale_carries_the_present_state() -> None:
    error = refused(HUMAN, "send", rec(state="done", parent="claude-p"), "old")
    assert error.code == "stale"
    assert error.extra == {"state": "done", "state_since": "t1"}


def test_an_answer_must_name_the_state() -> None:
    assert refused(HUMAN, "answer", rec()).code == "bad_request"


@pytest.mark.parametrize("action", ["send", "send_force", "answer", "kill"])
def test_subagents_and_then_the_dead_are_refused(action) -> None:
    assert refused(HUMAN, action, rec(state="dead", parent="claude-p"), "t1").code == "subagent"
    assert refused(HUMAN, action, rec(state="dead"), "t1").code == "dead"


@pytest.mark.parametrize("action", ["delete", "revive"])
def test_only_a_dead_agent_of_its_own_can_be_deleted_or_revived(action) -> None:
    rails.check(HUMAN, action, rec(state="dead"), "t1")
    assert refused(HUMAN, action, rec(state="done"), "t1").code == "alive"
    for state in ("working", "dead"):
        found = refused(HUMAN, action, rec(state=state, parent="claude-p"), "t1")
        assert found.code == "subagent"


def test_a_dead_agent_cannot_be_marked_but_can_be_labelled() -> None:
    assert refused(HUMAN, "mark", rec(state="dead")).code == "dead"
    rails.check(HUMAN, "label", rec(state="dead"))


def fake_proc(root: Path, chain: list[tuple[int, list[str], int]]) -> Path:
    for pid, argv, parent in chain:
        directory = root / str(pid)
        directory.mkdir(parents=True)
        (directory / "cmdline").write_bytes("\0".join(argv).encode() + b"\0")
        (directory / "stat").write_text(f"{pid} (a) name) S {parent} 1 1\n")
    return root


@pytest.mark.parametrize(
    "argv",
    [
        ["claude"],
        ["/opt/bin/.claude-wrapped", "--x"],
        ["codex", "exec"],
        ["node", "--max-old-space-size=1", "/usr/lib/node_modules/@scope/claude-code/cli.js"],
        ["bun", "/usr/lib/opencode/index.js"],
    ],
)
def test_an_ancestor_harness_is_noticed(tmp_path: Path, argv) -> None:
    proc = fake_proc(tmp_path, [(30, ["python3"], 20), (20, ["bash"], 10), (10, argv, 1)])
    assert rails.inside_agent({}, 30, proc=proc) == "unknown"
    actor = rails.cli_actor({}, 30, proc=proc)
    assert (actor.human, actor.agent, actor.surface) == (False, "unknown", "cli")


def test_outside_an_agent_is_a_person(tmp_path: Path) -> None:
    proc = fake_proc(
        tmp_path,
        [(30, ["python3", "claude.py"], 20), (20, ["node", "/srv/claudette/a.js"], 1)],
    )
    assert rails.inside_agent({}, 30, proc=proc) is None
    assert rails.cli_actor({}, 30, proc=proc) == Actor("cli", human=True)


def test_the_chain_is_bounded(tmp_path: Path) -> None:
    chain = [(100 + i, ["bash"], 101 + i) for i in range(8)] + [(108, ["claude"], 1)]
    assert rails.inside_agent({}, 100, proc=fake_proc(tmp_path, chain)) is None


def test_without_proc_only_the_environment_tells(tmp_path: Path) -> None:
    assert rails.inside_agent({}, 30, proc=tmp_path / "none") is None


def test_the_key_in_the_environment_names_the_agent(tmp_path: Path) -> None:
    env = {"ACTL_AGENT": "claude-abc", "ACTL_HOST_NAME": "box1"}
    assert rails.inside_agent(env, proc=tmp_path) == "box1/claude-abc"
    assert rails.cli_actor(env, proc=tmp_path) == Actor("cli", agent="box1/claude-abc")
    assert rails.inside_agent({"ACTL_AGENT": "../x"}, proc=tmp_path) == "unknown"
    assert rails.inside_agent({"ACTL_AGENT": ""}, proc=tmp_path) == "unknown"
