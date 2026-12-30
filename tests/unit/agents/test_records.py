from dataclasses import replace

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor

PERSON = Actor("cli", human=True)


def test_context_is_built_from_the_environment(isolated, monkeypatch) -> None:
    monkeypatch.setattr(records, "_current", None)
    ctx = records.context()
    assert ctx.host == "box1"
    assert ctx.paths.home == isolated
    assert ctx.paths.records_dir.is_dir()
    assert records.context() is ctx


def test_use_restores_the_previous_context(env) -> None:
    other = replace(env.ctx, host="box2")
    restore = records.use(other)
    assert records.context() is other
    restore()
    assert records.context() is env.ctx


def test_lists_and_cards(env) -> None:
    first, second = env.start(), env.start()
    agents.kill(first, actor=PERSON)
    assert {r.key for r in agents.list_agents()} == {first.key, second.key}
    assert [r.key for r in agents.list_agents(include_dead=False)] == [second.key]
    assert [c.key for c in agents.cards(include_dead=False)] == [second.key]
    assert agents.get(second.key).key == second.key


def test_a_record_handed_in_is_read_again(env) -> None:
    rec = env.start()
    agents.kill(rec.key, actor=PERSON)
    assert records.fetch(rec).state == "dead"
    with pytest.raises(Refused) as caught:
        records.fetch(replace(rec, host="box2"))
    assert caught.value.code == "unsupported"
    env.ctx.store.remove(rec.key)
    with pytest.raises(NotFound):
        records.fetch(rec)


def test_user_fields_are_written(env) -> None:
    rec = env.start()
    out = agents.set_user_fields(
        rec.key,
        {"pinned": True, "tags": ["a", "b"], "label": "l", "name": "nn", "seen_at": True},
        actor=PERSON,
    )
    assert (out.pinned, out.label, out.name) == (True, "l", "nn")
    assert list(out.tags) == ["a", "b"]
    assert out.seen_at
    out = agents.set_user_fields(rec.key, {"label": None, "name": None}, actor=PERSON)
    assert (out.label, out.name) == (None, None)


def test_a_mark_remembers_the_state_it_was_made_on(env) -> None:
    rec = env.start()
    mark = agents.set_user_fields(rec.key, {"mark": "done"}, actor=PERSON).mark
    assert (mark.state, mark.base_state, mark.base_since) == ("done", "idle", rec.state_since)
    assert agents.set_user_fields(rec.key, {"mark": None}, actor=PERSON).mark is None


@pytest.mark.parametrize(
    "fields",
    [
        {"pinned": "yes"},
        {"tags": "a"},
        {"tags": ["x"] * 21},
        {"tags": ["x" * 41]},
        {"tags": [1]},
        {"label": "x" * 81},
        {"label": 5},
        {"name": "x" * 41},
        {"seen_at": "yesterday"},
        {"mark": "dead"},
        {"state": "done"},
        {"spawned_by": "box1/claude-x"},
    ],
)
def test_invalid_user_fields_are_refused(env, fields) -> None:
    rec = env.start()
    with pytest.raises(Refused) as caught:
        agents.set_user_fields(rec.key, fields, actor=PERSON)
    assert caught.value.code == "bad_request"
    assert env.ctx.store.get(rec.key).rev == rec.rev


def test_nothing_is_written_when_one_field_is_bad(env) -> None:
    rec = env.start()
    with pytest.raises(Refused):
        agents.set_user_fields(rec.key, {"pinned": True, "label": 5}, actor=PERSON)
    assert env.ctx.store.get(rec.key).pinned is False


def test_refusals_for_viewers_and_the_dead(env) -> None:
    rec = env.start()
    with pytest.raises(Refused) as caught:
        agents.set_user_fields(rec.key, {"pinned": True}, actor=Actor("web", role="viewer"))
    assert caught.value.code == "viewer"
    agents.kill(rec.key, actor=PERSON)
    with pytest.raises(Refused) as caught:
        agents.set_user_fields(rec.key, {"mark": "idle"}, actor=PERSON)
    assert caught.value.code == "dead"
