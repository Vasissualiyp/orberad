import os
from dataclasses import replace

import pytest

from agentctl_core import agents
from agentctl_core.agents import records, watch
from agentctl_core.harness.base import SubInfo
from agentctl_core.kernel.clock import iso
from agentctl_core.model.types import Option, Patch, Permission, Question

pytestmark = pytest.mark.usefixtures("fresh")


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(watch, "_captured", {})


@pytest.fixture
def alive(monkeypatch):
    """Pids the pretend system knows nothing about."""
    gone: set[int] = set()

    def kill(pid, signal):
        if pid in gone:
            raise ProcessLookupError

    monkeypatch.setattr(os, "kill", kill)
    return gone


@pytest.fixture
def world(env, alive):
    env.harness.caps = env.harness.caps | {"scrape", "subagents"}
    env.patch = None
    env.infos = ()
    env.harness.scrape = lambda pane, rec=None: env.patch
    env.harness.subagents = lambda rec: env.infos
    return env


def set_record(env, key, **fields):
    return env.ctx.store.set_fields(key, fields, source="test")


def move(env, key, state, **fields):
    return env.ctx.store.set_state(key, state, source="test", event="t", fields=fields)


def scraped(env, seen):
    return watch.sweep(seen=seen).scraped


def test_missing_pane_and_dead_pid(world, alive) -> None:
    gone, replaced, healthy = world.start(), world.start(), world.start()
    world.tmux.live.pop(gone.tmux.pane_id)
    set_record(world, replaced.key, pid=999_999)
    alive.add(999_999)
    report = watch.sweep()
    assert set(report.dead) == {gone.key, replaced.key}
    assert agents.get(healthy.key).state != "dead"
    assert watch.sweep().dead == ()


def test_server_not_running_and_dead_pane(world) -> None:
    first, second = world.start(), world.start()
    pane = world.tmux.live[first.tmux.pane_id]
    world.tmux.live[first.tmux.pane_id] = replace(pane, dead=True)
    assert watch.sweep().dead == (first.key,)
    world.tmux.live.clear()
    assert watch.sweep().dead == (second.key,)


def test_a_record_with_no_hook_is_watched_for_ten_minutes(world) -> None:
    rec = world.start()
    assert scraped(world, {}) == (rec.key,)
    world.clock.advance(watch.FIRST_HOOK_S + 1)
    move(world, rec.key, "working", transcript_path=None, last_event_at=iso(clock=world.clock))
    assert scraped(world, {}) == ()


def hooked(env, state="working", **fields):
    rec = env.start()
    path = "/home/alice/t.jsonl"
    return move(env, rec.key, state, transcript_path=path, **fields)


def test_states_are_read_when_the_pane_changed(world) -> None:
    rec = hooked(world, "done")
    seen: dict[str, int] = {}
    assert scraped(world, seen) == (rec.key,)
    assert scraped(world, seen) == ()
    pane = world.tmux.live[rec.tmux.pane_id]
    world.tmux.live[rec.tmux.pane_id] = replace(pane, activity=7)
    assert scraped(world, seen) == (rec.key,)


def test_prompts_without_options_and_screen_questions_are_always_read(world) -> None:
    prompt = hooked(world, "needs_permission", permission=Permission("run"))
    question = hooked(world, "waiting_input", question=Question(kind="screen", parts=()))
    seen: dict[str, int] = {}
    scraped(world, seen)
    assert set(scraped(world, seen)) == {prompt.key, question.key}


@pytest.mark.parametrize("kind", ["permission", "claude"])
def test_an_open_prompt_is_read_every_ten_seconds(world, kind) -> None:
    if kind == "claude":
        rec = hooked(world, "waiting_input", question=Question(kind="claude", parts=()))
    else:
        permission = Permission("run", options=(Option(1, "Yes"),))
        rec = hooked(world, "needs_permission", permission=permission)
    seen = {rec.key: 0}
    scraped(world, seen)
    world.clock.advance(watch.PROMPT_EVERY_S)
    assert scraped(world, seen) == (rec.key,)


def test_a_quiet_working_agent(world) -> None:
    rec = hooked(world, "working", last_event_at=iso(clock=world.clock))
    seen: dict[str, int] = {}
    world.clock.advance(5)
    assert scraped(world, seen) == ()
    world.clock.advance(2)
    assert scraped(world, seen) == (rec.key,)
    pane = world.tmux.live[rec.tmux.pane_id]
    world.tmux.live[rec.tmux.pane_id] = replace(pane, activity=7)  # a spinner keeps it busy
    world.clock.advance(2)
    assert scraped(world, seen) == ()  # not on every pass
    world.clock.advance(3)
    assert scraped(world, seen) == (rec.key,)


def test_the_patch_is_applied_as_scrape(world) -> None:
    rec = world.start()
    world.patch = Patch("scrape", state="limited")
    watch.sweep()
    out = agents.get(rec.key)
    assert (out.state, out.source) == ("limited", "scrape")


def test_a_hook_that_moved_the_record_during_the_read_wins(world) -> None:
    rec = world.start()

    def scrape(pane, rec=None):  # a hook arrives while the screen is being read
        world.clock.advance(1)
        move(world, rec.key, "done", last_output="finished")
        return Patch("scrape", state="idle", fields={"attention": "x"})

    world.harness.scrape = scrape
    seen: dict[str, int] = {}
    assert scraped(world, seen) == (rec.key,)
    out = agents.get(rec.key)
    assert (out.state, out.last_output) == ("done", "finished") and rec.key not in seen
    world.harness.scrape = lambda pane, rec=None: Patch("scrape", fields={"background": "1 shell"})
    watch.sweep(seen=seen)  # a patch without a state keeps the state it was read in
    out = agents.get(rec.key)
    assert (out.state, out.background, out.source) == ("done", "1 shell", "scrape")


def test_no_budget_means_no_captures_but_still_liveness(world) -> None:
    gone = world.start()
    world.start()
    world.tmux.live.pop(gone.tmux.pane_id)
    report = watch.sweep(budget_s=0)
    assert report.dead == (gone.key,) and report.scraped == ()


def test_a_failing_record_does_not_stop_the_sweep(world) -> None:
    first, second = world.start(), world.start()

    def scrape(pane, rec=None):
        if rec.key == first.key:
            raise RuntimeError("bad screen")

    world.harness.scrape = scrape
    assert second.key in watch.sweep().scraped


def test_subagents_follow_the_harness(world) -> None:
    parent = hooked(world, "working", last_event_at=iso(clock=world.clock))
    world.infos = (SubInfo("a1", "working", title="look", prompt="find it"),)
    assert watch.sweep().subagents == 1
    key = "memory-sub-a1"
    sub = agents.get(key)
    assert (sub.parent, sub.task, sub.origin, sub.session_id) == (
        parent.key,
        "look",
        "subagent",
        "a1",
    )
    assert watch.sweep().subagents == 0
    world.infos = (SubInfo("a1", "working", last_output="half"),)
    watch.sweep()
    assert agents.get(key).last_output == "half"
    world.infos = (SubInfo("a1", "error", attention="API error"),)
    watch.sweep()
    assert (agents.get(key).state, agents.get(key).attention) == ("error", "API error")
    world.infos = ()
    watch.sweep()
    assert world.ctx.store.get(key) is None


def test_subagents_go_with_their_parent_and_tombstones_hold(world) -> None:
    parent = world.start()
    world.infos = (SubInfo("a1", "done"),)
    watch.sweep()
    world.tmux.live.pop(parent.tmux.pane_id)
    watch.sweep()
    assert world.ctx.store.get("memory-sub-a1") is None
    other = world.start()
    world.ctx.store.tombstone("memory-sub-a1")
    watch.sweep()
    assert world.ctx.store.get("memory-sub-a1") is None and agents.get(other.key)


def test_the_stamp_spaces_inline_sweeps(world) -> None:
    assert watch.maybe_sweep() is not None
    assert watch.maybe_sweep() is None
    stamp = records.context().paths.state_dir / watch.STAMP
    os.utime(stamp, (0, 0))
    assert watch.maybe_sweep() is not None


def test_listing_agents_sees_a_dead_one(world) -> None:
    rec = world.start()
    world.tmux.live.clear()
    assert [r.state for r in agents.list_agents() if r.key == rec.key] == ["dead"]


def test_the_worker_remembers_what_it_saw(world, monkeypatch) -> None:
    monkeypatch.setattr(watch, "_seen", {})
    rec = hooked(world, "done")
    watch.run_pass(None)
    assert watch._seen == {rec.key: 0}


def test_a_broken_store_gives_an_empty_report(world, monkeypatch) -> None:
    monkeypatch.setattr(world.ctx.store, "all", lambda: 1 / 0)
    assert watch.sweep().checked == 0
