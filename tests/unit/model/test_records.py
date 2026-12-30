from __future__ import annotations

import json
import threading

import pytest

from agentctl_core.kernel import store as kstore
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.records import TOMBSTONE_S, RecordStore
from agentctl_core.model.types import Agent, Limit, Mark, Patch, TmuxLoc

KEY = "fake-0a1b2c3d4e5f"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


@pytest.fixture
def records(paths: Paths, clock: FakeClock) -> RecordStore:
    journal = Journal(paths.journal_dir, clock=clock)
    return RecordStore(paths, host="box1", journal=journal, clock=clock)


def agent(key: str = KEY, **fields) -> Agent:
    return Agent(**{"key": key, "host": "box1", "kind": "fake", "source": "start", **fields})


def journaled(paths: Paths) -> list[dict]:
    files = sorted(paths.journal_dir.glob("*.jsonl"))
    return [json.loads(line) for f in files for line in f.read_text().splitlines()]


def on_disk(paths: Paths, key: str = KEY) -> dict:
    return json.loads((paths.records_dir / f"{key}.json").read_text())


def test_create_get_all(records: RecordStore, clock: FakeClock, paths: Paths) -> None:
    assert records.get(KEY) is None and records.all() == []
    rec = records.create(agent(cwd="/w"))
    assert (rec.rev, rec.v) == (1, 1)
    assert rec.state_since == rec.last_event_at == iso(clock=clock)
    assert records.get(KEY) == rec
    other = records.create(agent("fake-2"))
    assert records.all() == [rec, other]
    [added, _] = journaled(paths)
    assert added["name"] == "agent.added"
    assert added["data"] == {
        "key": KEY,
        "rev": 1,
        "kind": rec.kind,
        "cwd": "/w",
        "model": None,
        "origin": "user",
        "to": rec.state,
    }
    assert (added["scope"], added["origin"]) == (f"box1/{KEY}", "start")


def test_create_refuses_duplicates_and_bad_keys(records: RecordStore, paths: Paths) -> None:
    records.create(agent())
    with pytest.raises(Refused) as error:
        records.create(agent(task="other"))
    assert error.value.code == "bad_request"
    assert records.get(KEY).task == ""
    with pytest.raises(Refused):
        records.create(agent("fake-../../escape"))
    assert records.get("fake-../../escape") is None
    assert len(journaled(paths)) == 1


def test_apply_writes_and_journals_transitions(
    records: RecordStore, clock: FakeClock, paths: Paths
) -> None:
    records.create(agent())
    clock.advance(1)
    working = records.apply(KEY, Patch("UserPromptSubmit", state="working"), source="hook")
    clock.advance(5)
    same = records.apply(KEY, Patch("x", fields={"model": "m"}), source="hook")
    assert (working.rev, same.rev, same.model) == (2, 3, "m")
    changes = journaled(paths)[1:]
    assert [e["name"] for e in changes] == ["agent.changed"] * 2
    assert changes[0]["data"] == {
        "key": KEY,
        "rev": 2,
        "event": "UserPromptSubmit",
        "from": "idle",
        "to": "working",
    }
    assert changes[1]["data"] == {"key": KEY, "rev": 3, "event": "x"}
    assert records.get(KEY) == same


def test_an_ignored_patch_writes_nothing(records: RecordStore, paths: Paths) -> None:
    records.create(agent(state="dead"))
    assert records.apply(KEY, Patch("Stop", state="done"), source="hook") is None
    assert records.get(KEY).state == "dead"
    assert records.get(KEY).rev == 1
    assert len(journaled(paths)) == 1


def test_a_stray_patch_leaves_no_files(records: RecordStore, paths: Paths) -> None:
    for patch in (Patch("Stop", state="done"), Patch("x", reviving=True)):
        assert records.apply("fake-stray", patch, source="hook") is None
        assert records.apply("../bad", patch, source="hook") is None
    assert not list(paths.records_dir.glob("*fake-stray*"))
    assert journaled(paths) == []


def test_patch_values_take_their_declared_types(records: RecordStore) -> None:
    records.create(agent())
    rec = records.apply(
        KEY,
        Patch("x", state="limited", fields={"limit": {"text": "soon"}, "tmux": None}),
        source="hook",
    )
    assert rec.limit == Limit("soon")


def test_a_value_of_the_wrong_type_never_reaches_the_disk(
    records: RecordStore, paths: Paths
) -> None:
    records.create(agent())
    before = on_disk(paths)
    with pytest.raises(ValueError, match="pid"):
        records.apply(KEY, Patch("x", fields={"pid": "many"}), source="hook")
    assert on_disk(paths) == before


def test_set_fields(records: RecordStore, clock: FakeClock, paths: Paths) -> None:
    created = records.create(agent())
    clock.advance(60)
    loc = TmuxLoc("/s", 1, "%1")
    rec = records.set_fields(
        KEY, {"pinned": True, "tags": ("a",), "label": "l", "tmux": loc}, source="cli"
    )
    assert (rec.pinned, rec.tags, rec.label, rec.tmux) == (True, ("a",), "l", loc)
    # looking at an agent or pinning it is not activity of the agent
    assert rec.last_event_at == created.last_event_at
    assert rec.source == "cli"
    assert journaled(paths)[-1]["data"]["event"] == "fields"


def test_set_fields_works_on_dead_records(records: RecordStore) -> None:
    records.create(agent(state="dead"))
    assert records.set_fields(KEY, {"pinned": True}, source="cli").pinned


def test_set_fields_keeps_only_a_mark_that_holds(records: RecordStore) -> None:
    rec = records.create(agent())
    holding = Mark("done", "t", rec.state, rec.state_since)
    assert records.set_fields(KEY, {"mark": holding}, source="cli").mark == holding
    stale = Mark("done", "t", rec.state, "earlier")
    assert records.set_fields(KEY, {"mark": stale}, source="cli").mark is None


@pytest.mark.parametrize("name", ["key", "host", "rev", "state", "state_since", "usage"])
def test_set_fields_refuses_what_the_store_owns(records: RecordStore, name: str) -> None:
    records.create(agent())
    with pytest.raises(Refused):
        records.set_fields(KEY, {name: "x"}, source="cli")


def test_changing_a_missing_record_is_not_found(records: RecordStore) -> None:
    with pytest.raises(NotFound):
        records.set_fields(KEY, {"pinned": True}, source="cli")
    with pytest.raises(NotFound):
        records.set_state(KEY, "dead", source="cli", event="kill")


def test_set_state(records: RecordStore, clock: FakeClock, paths: Paths) -> None:
    records.create(agent(state="working"))
    clock.advance(12)
    rec = records.set_state(KEY, "dead", source="cli", event="kill", fields={"last_output": "bye"})
    assert (rec.state, rec.last_output, rec.usage.working_s, rec.usage.turns) == (
        "dead",
        "bye",
        12.0,
        1,
    )
    assert rec.state_since == rec.last_event_at == iso(clock=clock)
    assert journaled(paths)[-1]["data"] == {
        "key": KEY,
        "rev": 2,
        "event": "kill",
        "from": "working",
        "to": "dead",
    }
    with pytest.raises(ValueError, match="state"):
        records.set_state(KEY, "gone", source="cli", event="x")


def test_set_state_expects_the_state_it_was_decided_on(
    records: RecordStore, clock: FakeClock, paths: Paths
) -> None:
    created = records.create(agent())
    clock.advance(1)
    working = records.set_state(
        KEY, "working", source="cli", event="send", expect_since=created.state_since
    )
    before = on_disk(paths)
    with pytest.raises(Refused) as error:
        records.set_state(KEY, "idle", source="cli", event="x", expect_since=created.state_since)
    assert error.value.code == "stale"
    assert error.value.extra == {"state": "working", "state_since": working.state_since}
    assert on_disk(paths) == before and len(journaled(paths)) == 2


def test_set_state_leaves_dead_only_when_reviving(records: RecordStore, paths: Paths) -> None:
    dead = records.create(agent(state="dead"))
    for since in (None, dead.state_since):
        with pytest.raises(Refused) as error:
            records.set_state(KEY, "working", source="cli", event="send", expect_since=since)
        assert error.value.code == "dead"
    assert on_disk(paths)["rev"] == 1
    # a kill that follows the agent's own SessionEnd
    assert records.set_state(KEY, "dead", source="cli", event="kill").state == "dead"
    revived = records.set_state(KEY, "idle", source="cli", event="resume", reviving=True)
    assert revived.state == "idle"


def test_remove(records: RecordStore, paths: Paths) -> None:
    records.create(agent())
    records.remove(KEY)
    records.remove(KEY)
    records.remove("../bad")
    assert records.get(KEY) is None
    assert list(paths.records_dir.glob("*")) == []
    assert [e["name"] for e in journaled(paths)] == ["agent.added", "agent.removed"]


def test_a_tombstoned_key_stays_quiet_until_a_person_returns(records: RecordStore) -> None:
    records.create(agent())
    records.tombstone(KEY)
    assert records.tombstoned(KEY)
    assert records.apply(KEY, Patch("Stop", state="done"), source="hook") is None
    rec = records.apply(
        KEY, Patch("UserPromptSubmit", state="working", reviving=True), source="hook"
    )
    assert rec.state == "working" and not records.tombstoned(KEY)


def test_a_reviving_patch_untombstones_a_deleted_key(records: RecordStore) -> None:
    records.tombstone(KEY)
    assert records.apply(KEY, Patch("SessionStart", reviving=True), source="hook") is None
    assert not records.tombstoned(KEY)


def test_tombstones_expire_and_are_pruned(
    records: RecordStore, clock: FakeClock, paths: Paths
) -> None:
    records.tombstone(KEY)
    records.untombstone("fake-never")
    clock.advance(TOMBSTONE_S - 1)
    assert records.tombstoned(KEY)
    clock.advance(2)
    assert not records.tombstoned(KEY)
    records.tombstone("fake-2")
    items = json.loads((paths.state_dir / "tombstones.json").read_text())["items"]
    assert list(items) == ["fake-2"]


def test_unknown_keys_survive_a_write(records: RecordStore, paths: Paths) -> None:
    records.create(agent())
    path = paths.records_dir / f"{KEY}.json"
    path.write_text(json.dumps({**on_disk(paths), "from_the_future": [1, 2]}))
    records.apply(KEY, Patch("x", state="working"), source="hook")
    records.set_fields(KEY, {"pinned": True}, source="cli")
    assert on_disk(paths)["from_the_future"] == [1, 2]


def test_concurrent_patches_lose_no_update(records: RecordStore, paths: Paths) -> None:
    records.create(agent())
    errors: list[BaseException] = []

    def work(i: int) -> None:
        try:
            for j in range(5):
                records.apply(KEY, Patch("x", fields={f"n{i}_{j}": 1}), source="hook")
        except BaseException as error:
            errors.append(error)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    rec = records.get(KEY)
    assert rec.rev == 41
    assert len(rec.extra) == 40
    # journal order is write order
    assert [e["data"]["rev"] for e in journaled(paths)] == list(range(1, 42))


def test_corrupt_and_foreign_files_are_skipped(records: RecordStore, paths: Paths) -> None:
    good = records.create(agent())
    (paths.records_dir / "fake-bad.json").write_text("{not json")
    (paths.records_dir / "fake-shape.json").write_text('{"key": "fake-shape"}')
    (paths.records_dir / "fake-other.json").write_text(json.dumps(on_disk(paths)))
    (paths.records_dir / "fake-new.json").write_text('{"key": "fake-new", "v": 99}')
    seen: list[str] = []
    callback = lambda path, moved, error: seen.append(path.name)  # noqa: E731
    kstore.on_corrupt.append(callback)
    try:
        assert records.all() == [good]
        assert records.all() == [good]
    finally:
        kstore.on_corrupt.remove(callback)
    assert seen == ["fake-bad.json"]


def test_an_unreadable_file_does_not_hide_the_others(records: RecordStore, paths: Paths) -> None:
    good = records.create(agent())
    (paths.records_dir / "fake-dir.json").mkdir()
    assert records.all() == [good]


def test_without_a_journal_nothing_is_recorded(paths: Paths) -> None:
    store = RecordStore(paths, host="box1")
    store.create(agent())
    store.set_state(KEY, "dead", source="cli", event="kill")
    store.remove(KEY)
    assert journaled(paths) == []


def test_a_title_reaches_the_journal_redacted(records: RecordStore, paths: Paths) -> None:
    token = "ghp_" + "a" * 36
    records.create(agent(name=f"deploy with {token}"))
    records.remove(KEY)
    titles = [e["data"].get("title") for e in journaled(paths)]
    assert titles == ["deploy with ‹redacted:github›"] * 2
