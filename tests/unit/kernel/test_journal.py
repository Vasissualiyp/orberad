import json
import os
import stat
import subprocess
import sys

import pytest

from agentctl_core.kernel.clock import FakeClock, parse
from agentctl_core.kernel.journal import Journal
from agentctl_core.model.types import Event

TS = "2030-01-01T12:00:00+00:00"


def test_line_format_and_round_trip(tmp_path):
    journal = Journal(tmp_path / "journal")
    journal.append(
        Event(name="agent.added", data={"key": "k"}, scope="box1/k", ts=TS, origin="cli")
    )
    path = tmp_path / "journal" / "2030-01-01.jsonl"
    raw = path.read_text()
    assert raw.endswith("\n") and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(raw) == {
        "v": 1,
        "ts": TS,
        "name": "agent.added",
        "scope": "box1/k",
        "origin": "cli",
        "pid": os.getpid(),
        "data": {"key": "k"},
    }
    ((offset, event),) = journal.read("2030-01-01")
    assert offset == len(raw.encode()) and event.id == f"2030-01-01:{offset}"
    assert (event.name, event.data, event.scope) == ("agent.added", {"key": "k"}, "box1/k")
    assert list(journal.read("2030-01-01", offset)) == []
    assert list(journal.read("2031-01-01")) == []
    assert journal.days() == ["2030-01-01"]
    with pytest.raises(ValueError):
        list(journal.read("../x"))


def test_the_day_is_the_utc_day_of_the_event(tmp_path):
    journal = Journal(tmp_path, clock=FakeClock(parse("2030-05-05T23:59:59+00:00")))
    journal.append(Event(name="a.b", ts="2030-01-02T01:00:00+02:00"))
    journal.append(Event(name="a.b"))  # ts from the clock
    assert journal.days() == ["2030-01-01", "2030-05-05"]
    with pytest.raises(ValueError):
        journal.append(Event(name="a.b", ts="yesterday"))


def test_strings_are_redacted_and_capped(tmp_path):
    journal = Journal(tmp_path)
    token = "ghp_" + "a" * 36
    journal.append(Event(name="a.b", data={"deep": [{"s": token}], "long": "x" * 900}, ts=TS))
    ((_, event),) = journal.read("2030-01-01")
    assert event.data["deep"][0]["s"] == "‹redacted:github›"
    assert len(event.data["long"]) == 500


def test_a_long_line_is_cut_then_refused(tmp_path):
    journal = Journal(tmp_path)
    journal.append(Event(name="a.b", data={f"k{i}": "é" * 400 for i in range(6)}, ts=TS))
    line = json.loads((tmp_path / "2030-01-01.jsonl").read_bytes())
    assert line["cut"] is True and len(line["data"]["k0"]) == 100
    with pytest.raises(ValueError):
        journal.append(Event(name="a.b", data={f"k{i}": "x" * 100 for i in range(60)}, ts=TS))
    assert len(list(journal.read("2030-01-01"))) == 1


def test_processes_write_whole_lines(tmp_path):
    code = (
        "import sys; from agentctl_core.kernel.journal import Journal\n"
        "from agentctl_core.model.types import Event\n"
        "j = Journal(sys.argv[1])\n"
        f"for i in range(100): j.append(Event(name='a.b', data={{'s': 'x' * 450}}, ts='{TS}'))\n"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], env=dict(os.environ))
        for _ in range(4)
    ]
    assert [proc.wait(timeout=60) for proc in procs] == [0] * 4
    lines = (tmp_path / "2030-01-01.jsonl").read_bytes().splitlines()
    assert len(lines) == 400 and all(json.loads(line)["data"]["s"] == "x" * 450 for line in lines)
