import os

from agentctl_core.kernel.clock import FakeClock, parse
from agentctl_core.kernel.journal import Journal, Tailer
from agentctl_core.model.types import Event

DAY = "2030-01-01"


def setup(tmp_path, **kwargs):
    clock = FakeClock(parse(f"{DAY}T23:00:00+00:00"))
    journal = Journal(tmp_path, clock=clock)
    return clock, journal, lambda: Tailer(tmp_path, clock=clock, **kwargs)


def names(events):
    return [e.name for e in events]


def add(journal, name, ts=""):
    journal.append(Event(name=name, ts=ts))


def test_start_at_end_or_begin(tmp_path):
    _, journal, tailer = setup(tmp_path)
    add(journal, "a.old", "2029-12-01T00:00:00+00:00")
    add(journal, "a.first")
    end = tailer()
    begin = Tailer(tmp_path, start="begin")
    add(journal, "a.second")
    assert names(end.poll()) == ["a.second"]
    assert names(begin.poll()) == ["a.old", "a.first", "a.second"]
    assert end.poll() == [] and begin.poll() == []


def test_a_missing_directory_is_fine(tmp_path):
    _, journal, tailer = setup(tmp_path / "none")
    follow = tailer()
    assert follow.poll() == []
    journal = Journal(tmp_path / "none")
    add(journal, "a.b", f"{DAY}T23:00:00+00:00")
    assert names(follow.poll()) == ["a.b"]


def test_a_partial_line_waits(tmp_path):
    _, _, tailer = setup(tmp_path)
    path = tmp_path / f"{DAY}.jsonl"
    path.write_bytes(b'{"name":"a.on')
    follow = tailer()
    assert follow.poll() == []
    with path.open("ab") as handle:
        handle.write(b'e"}\n{"name":"a.two"')
    (event,) = follow.poll()
    assert event.name == "a.one" and event.id.startswith(f"{DAY}:")
    with path.open("ab") as handle:
        handle.write(b"}\n")
    assert names(follow.poll()) == ["a.two"]


def test_ids_are_offsets(tmp_path):
    _, journal, tailer = setup(tmp_path)
    follow = tailer()
    add(journal, "a.one")
    add(journal, "a.two")
    events = follow.poll()
    size = (tmp_path / f"{DAY}.jsonl").stat().st_size
    assert events[1].id == f"{DAY}:{size}"
    ((_, rest),) = journal.read(DAY, int(events[0].id.split(":")[1]))
    assert rest.name == "a.two"


def test_day_change_finishes_the_old_file_first(tmp_path):
    clock, journal, tailer = setup(tmp_path)
    follow = tailer()
    add(journal, "a.late")
    clock.advance(7200)
    add(journal, "a.next")
    assert names(follow.poll()) == ["a.late", "a.next"]
    add(journal, "a.straggler", f"{DAY}T23:59:59+00:00")
    assert names(follow.poll()) == ["a.straggler"]


def test_a_tailer_that_slept_reads_every_day(tmp_path):
    clock, journal, tailer = setup(tmp_path)
    follow = tailer()
    for n in range(4):
        add(journal, f"a.d{n}")
        clock.advance(86400)
    assert names(follow.poll()) == ["a.d0", "a.d1", "a.d2", "a.d3"]
    assert follow.poll() == []
    clock.advance(-10 * 86400)  # a clock set back must not replay
    assert follow.poll() == []


def test_truncated_and_replaced_files_are_reread(tmp_path):
    _, journal, tailer = setup(tmp_path)
    add(journal, "a.one")
    add(journal, "a.two")
    follow = tailer()
    path = tmp_path / f"{DAY}.jsonl"
    path.write_bytes(b'{"name":"a.cut"}\n')
    assert names(follow.poll()) == ["a.cut"]
    other = tmp_path / "other"
    other.write_bytes(b'{"name":"a.new"}\n{"name":"a.newer"}\n')
    os.replace(other, path)
    assert names(follow.poll()) == ["a.new", "a.newer"]


def test_bad_lines_are_skipped(tmp_path):
    _, _, tailer = setup(tmp_path)
    follow = tailer()
    bad = [
        b"junk",
        b"[]",
        b"{}",
        b'{"name":1}',
        b'{"name":"a.b","data":3}',
        b'{"name":"a.b","ts":5}',
        b"\xff",
        b"[" * 100000,
    ]
    (tmp_path / f"{DAY}.jsonl").write_bytes(b"\n".join([*bad, b'{"name":"a.ok"}', b""]))
    assert names(follow.poll()) == ["a.ok"]
