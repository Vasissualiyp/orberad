import dataclasses
import importlib
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, Agent, Limit, Question, StartSpec, Turn, TurnPage

lifecycle = importlib.import_module("agentctl_core.agents.lifecycle")
PERSON = Actor("cli", human=True)


def ref(rec: Agent) -> str:
    return f"box1/{rec.key}"


def set_state(env, rec, state, **fields):
    return env.ctx.store.set_state(rec.key, state, source="t", event="t", fields=fields)


def test_delete_removes_what_belongs_to_a_dead_record(env, monkeypatch) -> None:
    forgotten: list[str] = []
    monkeypatch.setattr(lifecycle, "forget", forgotten.append)
    rec = env.start()
    env.ctx.store.create(Agent(key="memory-sub-1", host="box1", kind="memory", parent=rec.key))
    with pytest.raises(Refused) as caught:
        agents.delete(ref(rec), actor=PERSON)
    assert caught.value.code == "alive"
    set_state(env, rec, "dead")
    assert agents.delete(ref(rec), actor=PERSON) == ref(rec)
    assert env.ctx.store.all() == [] and not Path(rec.run_dir).exists()
    assert forgotten == [rec.key] and "agent.deleted" in env.journal()[-1]


def test_a_run_dir_outside_the_state_tree_stays(env, tmp_path) -> None:
    other = tmp_path / "precious"
    other.mkdir()
    env.ctx.store.create(
        Agent(key="memory-1", host="box1", kind="memory", state="dead", run_dir=str(other))
    )
    agents.delete("box1/memory-1", actor=PERSON)
    assert other.exists()


def test_delete_dead_gives_one_result_each(env) -> None:
    live, dead = env.start(), env.start()
    set_state(env, dead, "dead")
    refs = (ref(live), ref(dead), "box1/memory-ffffffffffff")
    tried = agents.delete_dead(refs, actor=PERSON, dry_run=True)
    assert [(r.eligible, r.deleted, r.code) for r in tried] == [
        (False, False, "alive"),
        (True, False, ""),
        (False, False, "not_found"),
    ]
    assert [r.deleted for r in agents.delete_dead(refs, actor=PERSON)] == [False, True, False]
    assert [r.key for r in env.ctx.store.all()] == [live.key]


def test_continue_reaches_limits_that_have_ended(env) -> None:
    now = env.clock.now()
    resets = {"past": now - 1, "unknown": None, "future": now + 60}
    recs = {}
    for name, reset in resets.items():
        recs[name] = set_state(env, env.start(), "limited", limit=Limit(reset_at=reset))
    sub = dataclasses.replace(recs["past"], key="memory-sub-1", parent=recs["past"].key)
    env.ctx.store.create(dataclasses.replace(sub, rev=0))
    assert agents.continue_(kind="other", actor=PERSON) == []
    sent = agents.continue_(actor=PERSON)
    assert sorted(sent) == sorted([ref(recs["past"]), ref(recs["unknown"])])
    assert [text for _, text in env.harness.submitted] == ["continue", "continue"]
    with pytest.raises(Refused):
        agents.continue_(actor=Actor("web", role="viewer"))


def test_wait(env) -> None:
    idle, busy = env.start(), env.start(prompt="go")
    assert agents.wait([ref(idle)]).timed_out is False and env.clock.monotonic() == 0
    result = agents.wait([ref(idle), ref(busy)], timeout=2)
    assert result.timed_out and [c.ref for c in result.pending] == [ref(busy)]
    assert not agents.wait([ref(idle), ref(busy)], any_=True).timed_out
    sleep = env.clock.sleep

    def finish(seconds: float) -> None:
        sleep(seconds)
        set_state(env, busy, "dead")

    env.clock.sleep = finish
    done = agents.wait([ref(busy)], timeout=5)
    assert not done.timed_out and done.done[0].ref == ref(busy)
    with pytest.raises(NotFound):
        agents.wait(["box1/memory-nope"])


def finishing(env, output: str = "from the record"):
    """A harness whose agent is done as soon as it is looked at."""
    sleep = env.clock.sleep

    def finish(seconds: float) -> None:
        sleep(seconds)
        for rec in env.ctx.store.all():
            if rec.state == "working":
                set_state(env, rec, "done", last_output=output)

    env.clock.sleep = finish


def spec(env, **fields) -> StartSpec:
    return StartSpec("memory", str(env.project), PERSON, prompt="go", **fields)


def test_run_returns_the_last_words_and_writes_them(env, tmp_path) -> None:
    finishing(env)
    out = tmp_path / "answer.txt"
    result = agents.run(spec(env), out=str(out), kill=True)
    assert (result.state, result.text, result.timed_out) == ("done", "from the record", False)
    assert out.read_text() == "from the record" and result.out_path == str(out)
    assert result.card.state == "dead" and env.tmux.killed
    env.harness.caps |= {"transcript"}
    turns = (Turn("1", text="said"), Turn("2", role="user", text="asked"))
    env.harness.transcript = lambda rec, limit=40: TurnPage(turns, cursor="")
    assert agents.run(spec(env), out=str(out), force=True).text == "said"


def test_run_refuses_a_file_before_it_starts(env, tmp_path) -> None:
    (tmp_path / "there").write_text("keep")
    (tmp_path / "link").symlink_to(tmp_path / "there")
    state = env.ctx.paths.state_dir / "x"
    for out, force in (("there", False), ("link", True), (str(state), False)):
        with pytest.raises(Refused):
            agents.run(spec(env), out=str(tmp_path / out), force=force)
    with pytest.raises(Refused):
        agents.run(StartSpec("memory", str(env.project), PERSON))
    assert env.ctx.store.all() == [] and (tmp_path / "there").read_text() == "keep"


def trusting(env, **fields):
    rec = env.start()
    (Path(rec.run_dir) / "pretrust").touch()
    question = Question(kind="screen", id=fields.pop("qid", "trust"), parts=())
    return set_state(env, rec, "waiting_input", question=question)


def test_pretrust_answers_only_the_trust_dialog_and_only_once(env) -> None:
    other = trusting(env, qid="menu")
    lifecycle.pretrust()
    assert env.harness.answers == [] and (Path(other.run_dir) / "pretrust").exists()
    rec = trusting(env)
    lifecycle.pretrust()
    lifecycle.pretrust()
    [(key, answer)] = env.harness.answers
    assert key == rec.key and answer.parts[0]["values"] == ["Yes, I trust this folder"]
    assert any("agent.pretrusted" in line for line in env.journal())


def test_pretrust_gives_up_after_two_minutes_and_needs_the_marker(env) -> None:
    rec = trusting(env)
    env.clock.advance(121)
    lifecycle.pretrust()
    assert env.harness.answers == [] and not (Path(rec.run_dir) / "pretrust").exists()
    unmarked = env.start()
    set_state(
        env, unmarked, "waiting_input", question=Question(kind="screen", id="trust", parts=())
    )
    lifecycle.pretrust()
    assert env.harness.answers == []
