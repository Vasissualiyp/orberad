import importlib
import shutil
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.agents import watch
from agentctl_core.kernel.errors import Refused, TmuxError
from agentctl_core.model.types import Actor

revive = importlib.import_module("agentctl_core.agents.revive")
PERSON = Actor("cli", human=True)


@pytest.fixture(autouse=True)
def boot(monkeypatch):
    now = {"id": "boot-1"}
    monkeypatch.setattr(revive, "boot_id", lambda: now["id"])
    monkeypatch.setattr(revive, "_alive", lambda pid: False)
    return now


def started(env, session_id="s1", **fields):
    rec = env.start(**fields)
    return env.ctx.store.set_fields(rec.key, {"session_id": session_id}, source="t")


def note(env, *, force=True):
    revive.update(env.ctx.store.all(), env.tmux.panes(), force=force)


def crash(env):
    env.tmux.live.clear()
    for rec in env.ctx.store.all():
        if rec.state != "dead":
            env.ctx.store.set_state(rec.key, "dead", source="watch", event="watch")


def pending():
    return [r.key for r in agents.revive_pending()]


def test_a_vanished_server_leaves_its_agents_pending(env, monkeypatch) -> None:
    rec = started(env)
    started(env, session_id=None)  # nothing to resume
    note(env)
    monkeypatch.setattr(revive, "_alive", lambda pid: True)
    assert pending() == []
    crash(env)
    monkeypatch.setattr(revive, "_alive", lambda pid: False)
    note(env)
    assert pending() == [rec.key]
    assert revive.discard() == 1 and pending() == []


def test_the_list_is_written_at_most_every_45_s(env) -> None:
    started(env)
    note(env, force=False)
    second = started(env, session_id="s2")
    env.clock.advance(10)
    note(env, force=False)
    crash(env)
    assert second.key not in pending()


def test_agents_of_a_living_server_that_ended_are_not_pending(env) -> None:
    rec = started(env)
    note(env)
    env.ctx.store.set_state(rec.key, "dead", source="hook", event="SessionEnd")
    env.start()
    note(env)  # the server still has panes: its entry is rewritten without the ended one
    assert pending() == []


def test_kill_and_delete_forget(env) -> None:
    first, second = started(env), started(env, session_id="s2")
    note(env)
    agents.kill(f"box1/{first.key}", actor=PERSON)
    crash(env)
    assert pending() == [second.key]
    agents.delete(f"box1/{second.key}", actor=PERSON)
    assert pending() == []


def test_a_reboot_whose_server_reuses_the_pid_loses_nothing(env, boot) -> None:
    old = started(env)
    note(env)
    crash(env)
    boot["id"] = "boot-2"
    started(env, session_id="s2")
    note(env)
    assert pending() == [old.key]


def test_revive_resumes_in_the_same_record(env) -> None:
    env.harness.files = {"settings.json": "{}"}
    rec = started(env, tmux_session="work")
    with pytest.raises(Refused) as caught:
        agents.revive(f"box1/{rec.key}", actor=PERSON)
    assert caught.value.code == "alive"
    crash(env)
    back = agents.revive(f"box1/{rec.key}", actor=PERSON)
    assert (back.key, back.state, back.session_id) == (rec.key, "idle", "s1")
    assert back.tmux.pane_id != rec.tmux.pane_id and back.pid != rec.pid
    launch = env.harness.launches[-1]
    assert (launch.resume, launch.prompt) == ("s1", None)
    assert env.tmux.windows[-1]["session"] == "work"
    assert "hook_order" in back.extra and pending() == []
    assert any("agent.revived" in line for line in env.journal())


def test_a_numbered_session_is_not_recreated_and_refusals(env) -> None:
    rec = started(env, tmux_session="3")
    crash(env)
    agents.revive(f"box1/{rec.key}", actor=PERSON)
    assert env.tmux.windows[-1]["session"] == "actl-demo-project"
    other = started(env, session_id=None)
    crash(env)
    with pytest.raises(Refused) as caught:
        agents.revive(f"box1/{other.key}", actor=PERSON)
    assert caught.value.code == "unsupported"


def test_a_failed_revive_leaves_the_record_dead(env) -> None:
    rec = started(env)
    note(env)
    crash(env)
    env.tmux.fail = "no tmux"
    with pytest.raises(TmuxError):
        agents.revive(f"box1/{rec.key}", actor=PERSON)
    assert env.ctx.store.get(rec.key).state == "dead" and pending() == [rec.key]


def test_boot_mode(env, boot, tmp_path) -> None:
    gone = tmp_path / "gone"
    gone.mkdir()
    old = started(env, session_id="old")
    note(env)
    crash(env)
    env.clock.advance(8 * 86400)
    boot["id"] = "boot-2"
    fine, broken = started(env), started(env, session_id="s2", cwd=str(gone))
    note(env)
    crash(env)
    boot["id"] = "boot-3"
    shutil.rmtree(gone)
    tried = agents.revive_boot(actor=PERSON, dry_run=True)
    assert len(tried.would_start) == 2 and tried.pending == 1 and tried.started == ()
    done = agents.revive_boot(actor=PERSON)
    assert [c.ref for c in done.started] == [f"box1/{fine.key}"]
    assert [f["ref"] for f in done.failed] == [f"box1/{broken.key}"] and done.pending == 2
    assert old.key in pending()
    again = agents.revive_boot(actor=PERSON)
    assert again.skipped and not again.started


def test_the_watcher_keeps_the_list_and_removes_old_temporary_files(env) -> None:
    rec = started(env)
    leftover = env.ctx.paths.records_dir / ".memory-1.json.abc.tmp"
    leftover.touch()
    watch.sweep()
    assert leftover.exists()
    import os

    os.utime(leftover, (0, 0))
    watch.sweep()
    assert not leftover.exists()
    assert rec.key in Path(env.ctx.paths.state_dir / "revive.json").read_text()


def person_exit(env, rec, reason="prompt_input_exit") -> None:
    from agentctl_core.harness import prompts

    end = prompts.session_end("SessionEnd", {"reason": reason}, rec)
    env.ctx.store.apply(rec.key, end, source="hook")


def test_an_agent_a_person_exited_is_not_pending_even_with_its_server(env) -> None:
    exited, lost = started(env), started(env, session_id="s2")
    note(env)
    person_exit(env, exited)
    person_exit(env, lost, reason="other")  # the terminal went away
    crash(env)  # the last pane took the server with it
    assert pending() == [lost.key]
    back = agents.revive(f"box1/{exited.key}", actor=PERSON)
    assert back.extra.get("ended") is None


def test_the_exit_counts_when_its_hook_comes_after_the_watcher(env) -> None:
    rec = started(env)
    note(env)
    crash(env)
    assert pending() == [rec.key]
    person_exit(env, rec)
    assert pending() == [] and env.ctx.store.get(rec.key).state == "dead"


def test_a_session_id_is_never_an_option_of_the_harness(env) -> None:
    """A hook, so the agent, reports the session id, and `--resume` takes an optional value."""
    rec = started(env, session_id="--dangerously-skip-permissions")
    crash(env)
    windows = len(env.tmux.live)
    with pytest.raises(Refused) as refused:
        agents.revive(rec.key, actor=PERSON)
    assert refused.value.code == "bad_request"
    assert env.ctx.store.get(rec.key).state == "dead" and len(env.tmux.live) == windows
