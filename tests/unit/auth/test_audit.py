from __future__ import annotations

import json
import stat

import pytest

from agentctl_core.auth.audit import Audit
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor

FIELDS = [
    "ts",
    "action",
    "result",
    "surface",
    "device",
    "device_name",
    "address",
    "target",
    "args",
    "error",
    "code",
]


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


@pytest.fixture
def audit(paths: Paths) -> Audit:
    return Audit(paths, clock=FakeClock())


def test_line_format(audit, paths) -> None:
    audit.write(
        "kill",
        result="ok",
        actor=Actor("web", device="0a0b0c0d"),
        device_name="phone",
        address="192.0.2.1",
        target="box1/fake-0a",
        args={"n": 1, "tags": ["x"]},
    )
    path = paths.auth_dir / "audit.jsonl"
    line = json.loads(path.read_text())
    assert list(line) == FIELDS
    assert line["ts"].startswith("2030-")
    assert (line["surface"], line["device"], line["args"]) == (
        "web",
        "0a0b0c0d",
        {"n": 1, "tags": ["x"]},
    )
    assert line["error"] is None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    audit.write("x", result="ok")
    assert audit.tail()[-1]["surface"] is None
    assert [e["action"] for e in audit.tail(1)] == ["x"]
    assert audit.tail(0) == []


def test_redaction_and_caps(audit) -> None:
    secret = "sk-ant-" + "a" * 30
    deep: dict = {}
    deep["self"] = deep
    audit.write(
        "send",
        result="error",
        args={
            "text": "y" * 180 + " " + secret,
            "long": "y" * 500,
            "nested": [{"k": f"password={secret}"}],
            "code": "ABCD2345",
            "Token": "t0p",
            "deep": deep,
            "many": list(range(1000)),
            "object": object,
        },
        error=secret + " " + "z" * 500,
    )
    (line,) = audit.tail()
    text = json.dumps(line, ensure_ascii=False)
    assert "sk-ant-" not in text and "ABCD2345" not in text and "t0p" not in text
    assert len(line["args"]["long"]) == 200 and len(line["error"]) == 200
    assert len(line["args"]["many"]) == 50


def test_odd_characters_stay_one_line(audit, paths) -> None:
    audit.write("a", result="ok", args={"t": "one two\nthree \udcff"})
    audit.write("b", result="ok")
    assert (paths.auth_dir / "audit.jsonl").read_bytes().count(b"\n") == 2
    assert [e["action"] for e in audit.tail()] == ["a", "b"]


def test_rotation(paths) -> None:
    audit = Audit(paths, clock=FakeClock(), max_lines=20)
    for i in range(520):
        audit.write(str(i), result="ok")
    assert len(audit.tail(10_000)) == 520
    audit.write("520", result="ok")
    kept = audit.tail(10_000)
    assert [e["action"] for e in kept] == [str(i) for i in range(501, 521)]
    path = paths.auth_dir / "audit.jsonl"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(paths.auth_dir.glob(".audit-*"))


def test_rotation_counts_other_writers(paths) -> None:
    one = Audit(paths, clock=FakeClock(), max_lines=20)
    two = Audit(paths, clock=FakeClock(), max_lines=20)
    for _ in range(300):
        one.write("one", result="ok")
        two.write("two", result="ok")
    assert len(one.tail(10_000)) < 521


def test_unreadable_lines_are_skipped(audit, paths) -> None:
    audit.write("a", result="ok")
    with (paths.auth_dir / "audit.jsonl").open("a") as handle:
        handle.write("{half\n[1]\n")
    assert [e["action"] for e in audit.tail()] == ["a"]


def test_write_never_raises(audit, paths) -> None:
    paths.auth_dir.parent.mkdir(parents=True, exist_ok=True)
    paths.auth_dir.write_text("a file where the directory should be")
    audit.write("a", result="ok", args={"x": 1})


def test_missing_file(audit) -> None:
    assert audit.tail() == []


@pytest.mark.parametrize("key", ["password", "otp", "recovery", "credential", "attempt", "Secret"])
def test_what_a_sign_in_sends_is_never_written(audit, key: str) -> None:
    audit.write("login", result="denied", args={key: "XY7QK-2M9PL", "provider": "password"})
    (line,) = audit.tail()
    assert "XY7QK-2M9PL" not in json.dumps(line) and line["args"]["provider"] == "password"
