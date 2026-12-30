import re
from dataclasses import replace

import pytest

from agentctl_core import agents
from agentctl_core.agents import names, records
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.errors import Ambiguous, NotFound, Refused
from agentctl_core.model.types import Actor, Agent

PERSON = Actor("cli", human=True)


def configure(env, data) -> None:
    env.restore = records.use(replace(env.ctx, config=configuration.Config(data)))


@pytest.fixture
def words(env, tmp_path):
    path = tmp_path / "words.txt"
    path.write_text("# a list\nOtter\nbadger\nbeaver\nmarten\n")
    configure(env, {"names": {"category": str(path)}})
    yield env
    env.restore()


def add(env, key, **fields) -> Agent:
    rec = Agent(key=key, host="box1", kind="memory", **fields)
    given = names.assign(rec)
    return env.ctx.store.create(replace(rec, **given))


def test_names_come_in_order_per_host(words) -> None:
    assert [add(words, f"memory-a{i}").name for i in (1, 2)] == ["otter", "badger"]
    assert names.assign(Agent(key="memory-z", host="box2", kind="memory")) == {
        "name": "otter",
        "name_seq": 1,
    }
    assert add(words, "memory-a3").name_seq == 3


def test_a_word_of_a_live_agent_is_skipped(words) -> None:
    words.ctx.store.create(Agent(key="memory-x", host="box1", kind="memory", name="Otter"))
    assert add(words, "memory-a1").name == "badger"


def test_the_counter_is_rebuilt_from_the_records(words) -> None:
    add(words, "memory-a1")
    add(words, "memory-a2")
    (words.ctx.paths.state_dir / "names.json").unlink()
    assert add(words, "memory-a3").name == "beaver"


def test_successors_count_up_even_past_dead_ones(words) -> None:
    first = add(words, "memory-a1")

    def follow(key, parent):
        given = names.assign(Agent(key=key, host="box1", kind="memory"), successor_of=parent)
        return words.ctx.store.create(Agent(key=key, host="box1", kind="memory", **given))

    second = follow("memory-a2", first)
    assert second.name == "otter-2"
    words.ctx.store.set_state(second.key, "dead", source="t", event="t")
    assert follow("memory-a3", first).name == "otter-3"
    words.ctx.store.remove("memory-a3")
    assert follow("memory-a4", second).name == "otter-4"


def test_a_resumed_session_keeps_its_name(words) -> None:
    old = add(words, "memory-a1", session_id="s1", state="dead")
    new = add(words, "memory-a2", session_id="s1")
    assert (new.name, new.name_seq) == (old.name, old.name_seq)


def test_no_name_for_subagents_given_names_or_when_off(words) -> None:
    assert names.assign(Agent(key="memory-s", host="box1", kind="memory", parent="a")) == {}
    assert names.assign(Agent(key="memory-s", host="box1", kind="memory", name="mine")) == {}
    configure(words, {"names": {"enabled": False}})
    assert names.assign(Agent(key="memory-s", host="box1", kind="memory")) == {}
    assert names.display(Agent(key="memory-s", host="box1", kind="memory", name="mine")) == (
        None,
        False,
    )


def test_display_and_a_derived_name(words) -> None:
    rec = Agent(key="memory-a1", host="box1", kind="memory")
    name, derived = names.display(rec)
    assert derived and name in {"otter", "badger", "beaver", "marten"}
    assert names.display(rec) == (name, True)
    assert names.display(replace(rec, name="kit")) == ("kit", False)
    assert names.display(replace(rec, parent="p")) == (None, False)
    assert names.lookup(name, [rec], host="box1") == []


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("a", "2-24"),
        ("1ab", "2-24"),
        ("a--b", "2-24"),
        ("ab-", "2-24"),
        ("a" * 25, "2-24"),
        ("a b", "2-24"),
        ("cafe", "hex"),
        ("beef12", "hex"),
        ("Send", "reserved"),
        ("working", "reserved"),
        ("claude", "reserved"),
        ("all", "reserved"),
        ("otter-2", "successors"),
        ("WREN", "taken"),
    ],
)
def test_check_refuses(name, why) -> None:
    others = [Agent(key="w", host="box1", kind="memory", name="wren")]
    with pytest.raises(Refused, match=why) as caught:
        names.check(name, others)
    assert caught.value.code == "bad_request"


def test_check_accepts_what_is_free() -> None:
    dead = Agent(key="memory-d", host="box1", kind="memory", name="wren", state="dead")
    own = Agent(key="o", host="box1", kind="memory", name="lark")
    assert names.check(" wren ", [dead]) == "wren"
    assert names.check("Lark", [own], self_key="o") == "Lark"
    assert names.check("bee", []) == "bee"


def test_rename_clear_and_journal(env) -> None:
    rec = env.start()
    assert agents.rename(rec.key, "kestrel", actor=PERSON).name == "kestrel"
    assert any('"agent.renamed"' in line for line in env.journal())
    with pytest.raises(Refused):
        agents.rename(env.start().key, "Kestrel", actor=PERSON)
    assert agents.rename(rec.key, None, actor=PERSON).name is None
    env.ctx.store.create(Agent(key="memory-sub", host="box1", kind="memory", parent=rec.key))
    with pytest.raises(Refused) as caught:
        agents.rename("memory-sub", "plover", actor=PERSON)
    assert caught.value.code == "subagent"


def test_lookup(env) -> None:
    def rec(key, name, **fields):
        return Agent(key=key, host="box1", kind="memory", name=name, **fields)

    found = [
        rec("memory-a", "otter"),
        rec("memory-b", "ottilie"),
        rec("memory-c", "ott"),
        rec("memory-s", "heron", parent="memory-a"),
        rec("memory-d", "wren", state="dead"),
        rec("memory-e", "wren"),
    ]

    def keys(text):
        return [r.key for r in names.lookup(text, found, host="box1")]

    assert keys("OTTER") == ["memory-a"]
    assert keys("ott") == ["memory-c"]  # an exact name beats a prefix
    assert keys("otti") == ["memory-b"]
    assert keys("box1/otter") == ["memory-a"]
    assert keys("box2/otter") == keys("ot") == keys("heron") == []
    assert keys("wren") == ["memory-e"]
    env.ctx.store.create(rec("memory-a1", "plover"))
    env.ctx.store.create(rec("memory-a2", "plume"))
    assert agents.get("box1/plover").key == "memory-a1"
    with pytest.raises(NotFound):
        agents.get("pl")
    env.ctx.store.create(rec("memory-a3", "plumage"))
    with pytest.raises(Ambiguous, match=r"plumage.*plume"):
        agents.get("plu")


def test_every_shipped_list_is_usable() -> None:
    lists = sorted(names.WORDS_DIR.glob("*.txt"))
    assert [p.stem for p in lists] == ["animals", "birds", "trees"]
    for path in lists:
        found = names.words(path.stem)
        assert 150 <= len(found) <= 250 and len(set(found)) == len(found)
        for word in found:
            assert re.fullmatch("[a-z]{3,10}", word), word
            assert names.check(word, []) == word


def test_a_broken_list_falls_back(tmp_path, env) -> None:
    empty = tmp_path / "empty.txt"
    empty.write_text("# nothing\n\n")
    binary = tmp_path / "binary.txt"
    binary.write_bytes(b"\xff\xfe\x00")
    for category in ("nothere", str(empty), str(binary)):
        assert names.words(category) == ("agent",)


def test_category_by_host(env) -> None:
    configure(env, {"names": {"hosts": {"box1": "trees"}}})
    assert (names.category_for("box1"), names.category_for("box2")) == ("trees", "animals")
    env.restore()
