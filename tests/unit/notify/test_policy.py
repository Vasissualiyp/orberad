"""A device's settings, its quiet hours and the rate limits."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agentctl_core.kernel.clock import iso
from agentctl_core.notify import policy


def at(hhmm: str) -> float:
    hour, minute = map(int, hhmm.split(":"))
    return datetime(2030, 1, 15, hour, minute, tzinfo=UTC).timestamp()


NOW = at("12:00")


def note(kind: str = "done", ref: str | None = "box1/c-1", since: str = "s1", **over) -> dict:
    return {"id": "n-1", "kind": kind, "ref": ref, "since": since, **over}


def settings(**over) -> dict:
    return policy.normalise(over)


def check(gate: policy.Gate, item: dict, conf: dict | None = None, now: float = NOW, on=True):
    return gate.check(item, "d1", conf or settings(), now=now, default_on=on)


@pytest.mark.parametrize("junk", [None, 3, "x", [], {"unknown": 1}])
def test_junk_is_the_default(junk) -> None:
    assert policy.normalise(junk) == policy.DEFAULTS


def test_bad_values_are_dropped() -> None:
    found = policy.normalise(
        {
            "kinds": {"done": False, "error": "no", 3: True},
            "show_text": "yes",
            "quiet": {"from": "25:00", "to": "07:00", "tz": "UTC"},
            "muted_until": "soon",
            "channels": {"webpush": False, "sample-c.log": False, "page": 1},
        }
    )
    assert found["kinds"] == {"done": False} and found["show_text"] is False
    assert found["quiet"] is None and found["muted_until"] is None
    assert found["channels"] == {"webpush": False, "page": True, "sample-c.log": False}
    for tz in ("Nowhere/Here", "../etc/passwd", "+99:00", ""):
        assert policy.normalise({"quiet": {"from": "01:00", "to": "02:00", "tz": tz}})["quiet"] is (
            None
        )


def test_defaults_are_not_shared() -> None:
    policy.normalise({})["channels"]["webpush"] = False
    assert policy.DEFAULTS["channels"]["webpush"] is True


@pytest.mark.parametrize(
    ("tz", "now", "inside"),
    [
        ("UTC", "23:00", True),
        ("UTC", "06:59", True),
        ("UTC", "07:00", False),
        ("UTC", "22:00", True),
        ("UTC", "12:00", False),
        ("+02:00", "20:30", True),  # 22:30 there
        ("+02:00", "06:00", False),
        ("-05:00", "11:00", True),  # 06:00 there
        ("Europe/Paris", "21:30", True),  # 22:30 in January
        ("Europe/Paris", "20:30", False),
    ],
)
def test_quiet_hours_wrap_midnight(tz: str, now: str, inside: bool) -> None:
    assert policy.in_quiet({"from": "22:00", "to": "07:00", "tz": tz}, at(now)) is inside


def test_quiet_off() -> None:
    assert not policy.in_quiet(None, NOW)
    assert not policy.in_quiet({"from": "12:00", "to": "12:00", "tz": "UTC"}, NOW)
    assert policy.in_quiet({"from": "11:00", "to": "13:00", "tz": "UTC"}, NOW)


def test_the_reasons_in_order() -> None:
    quiet = {"from": "00:00", "to": "23:59", "tz": "UTC"}
    every = settings(kinds={"done": False}, muted_until=iso(NOW + 60), quiet=quiet)
    gate = policy.Gate()
    gate.sent(note(), "d1", now=NOW)
    assert check(gate, note(), every) == "kind_off"
    every["kinds"] = {}
    assert check(gate, note(), every) == "muted"
    every["muted_until"] = iso(NOW - 1)
    assert check(gate, note(), every) == "quiet"
    assert check(gate, note()) == "duplicate"
    assert check(gate, note(since="s2")) == "too_soon"
    assert check(gate, note(since="s2"), now=NOW + 20) is None


def test_the_kind_default() -> None:
    gate = policy.Gate()
    assert check(gate, note("limited"), on=False) == "kind_off"
    assert check(gate, note("limited"), settings(kinds={"limited": True}), on=False) is None


def test_a_test_note_passes_toggle_mute_and_quiet() -> None:
    conf = settings(
        kinds={"test": False},
        muted_until=iso(NOW + 60),
        quiet={"from": "00:00", "to": "23:59", "tz": "UTC"},
    )
    assert check(policy.Gate(), note("test", ref=None), conf) is None


def test_a_different_blocking_kind_passes_the_gap() -> None:
    gate = policy.Gate()
    gate.sent(note("done"), "d1", now=NOW)
    assert check(gate, note("permission", since="s2")) is None
    gate.sent(note("permission", since="s2"), "d1", now=NOW)
    assert check(gate, note("permission", since="s3")) == "too_soon"
    assert check(gate, note("question", since="s3")) is None


def test_done_soon_after_a_prompt_is_not_lost() -> None:
    gate = policy.Gate()
    gate.sent(note("question"), "d1", now=NOW)
    # answered at once, the agent finishes within the gap: that is news too
    assert check(gate, note("done", since="s2"), now=NOW + 10) is None
    gate.sent(note("done", since="s2"), "d1", now=NOW + 10)
    assert check(gate, note("done", since="s3"), now=NOW + 15) == "too_soon"
    assert check(gate, note("limited", since="s3"), now=NOW + 15) == "too_soon"


def test_notes_without_an_agent_are_each_their_own() -> None:
    gate = policy.Gate()
    gate.sent(note("device", ref=None, since=None), "d1", now=NOW)
    assert check(gate, note("device", ref=None, since=None, id="n-2")) is None
    assert check(gate, note("device", ref=None, since=None)) == "duplicate"


def test_the_burst_cap() -> None:
    gate = policy.Gate()
    for number in range(30):
        gate.sent(note(ref=f"box1/c-{number}"), "d1", now=NOW)
    later = note(ref="box1/c-99")
    assert check(gate, later) == "burst"
    assert gate.check(later, "d2", settings(), now=NOW, default_on=True) is None
    assert check(gate, later, now=NOW + 600) is None


def test_the_memory_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy, "MEMORY", 3)
    gate = policy.Gate()
    for number in range(5):
        gate.sent(note(ref=f"box1/c-{number}"), "d1", now=NOW)
    assert check(gate, note(ref="box1/c-0"), now=NOW + 60) is None
    assert check(gate, note(ref="box1/c-4"), now=NOW + 60) == "duplicate"
