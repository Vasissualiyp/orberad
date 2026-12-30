from __future__ import annotations

import dataclasses
import subprocess

import pytest

from agentctl_core.harness.claude import HARNESS, submit
from agentctl_core.harness.fake import HARNESS as FAKE
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import TmuxError
from agentctl_core.model.types import Agent, Answer, Question, QuestionPart, TmuxLoc
from agentctl_core.tmux import server as tmux


class Recorder:
    """A tmux runner that notes the commands, their input and when they ran."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock, self.calls = clock, []

    def __call__(self, argv: list, **kwargs: object) -> subprocess.CompletedProcess:
        command = list(argv[3:])  # after the binary and "-S <socket>"
        while command[0].startswith("-"):  # further global flags
            command.pop(0)
        if command[0] == "send-keys" and "-l" not in command and "--" in command:
            command.remove("--")  # optional before key names
        self.calls.append((command, kwargs.get("input"), round(self.clock.now(), 3)))
        return subprocess.CompletedProcess(argv, 0, b"", b"")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock(start=0)
    monkeypatch.setattr(submit, "clock", fake)
    return fake


@pytest.fixture
def recorder(clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> Recorder:
    runner = Recorder(clock)
    server = tmux.TmuxServer("/tmp/x.sock", tmux_bin="tmux", runner=runner)
    monkeypatch.setattr(tmux, "server_for", lambda rec: server)
    return runner


REC = Agent(
    key="claude-0123456789ab", host="box1", kind="claude", tmux=TmuxLoc("/tmp/x.sock", pane_id="%3")
)


def test_short_text(recorder: Recorder) -> None:
    HARNESS.submit(REC, "hello")
    commands = [(call[0], call[2]) for call in recorder.calls]
    assert commands == [
        (["send-keys", "-t", "%3", "-l", "--", "hello"], 0),
        (["send-keys", "-t", "%3", "Enter"], 0.5),
        (["send-keys", "-t", "%3", "Enter"], 0.8),
    ]


def test_text_starting_with_a_dash(recorder: Recorder) -> None:
    HARNESS.submit(REC, "-n option?")
    assert recorder.calls[0][0][-2:] == ["--", "-n option?"]


@pytest.mark.parametrize("text", ["x" * 201, "two\nlines"])
def test_long_or_multi_line_text_is_pasted(recorder: Recorder, text: str) -> None:
    HARNESS.submit(REC, text)
    load, paste, *enters = recorder.calls
    assert load[0][:2] == ["load-buffer", "-b"]
    assert load[0][2].startswith("actl-")
    assert load[1] == text.encode()
    assert paste[0][0] == "paste-buffer"
    assert {"-d", "-p", "%3", load[0][2]} <= set(paste[0])
    assert [call[0][-1] for call in enters] == ["Enter", "Enter"]


def test_fake_presses_enter_once(recorder: Recorder) -> None:
    FAKE.submit(REC, "hello")
    assert [call[0][-1] for call in recorder.calls] == ["hello", "Enter"]


ASKING = dataclasses.replace(
    REC,
    state="waiting_input",
    question=Question("fake", (QuestionPart("q0", "Colour?"), QuestionPart("q1", "Sizes?"))),
)


@pytest.mark.parametrize(
    ("rec", "answer", "typed"),
    [
        (REC, Answer(choice="2", label="Yes, always"), ["2"]),
        (
            ASKING,
            Answer(
                parts=(
                    {"key": "q1", "values": ["S", "L"]},
                    {"key": "q0", "values": ["red"], "text": "no"},
                )
            ),
            ["red", "S, L"],
        ),
        (
            ASKING,
            Answer(parts=({"key": "q0", "text": "free"}, {"key": "q1", "values": ["M"]})),
            ["free", "M"],
        ),
    ],
)
def test_fake_answer_types_a_line_for_each_part(
    recorder: Recorder, rec: Agent, answer: Answer, typed: list[str]
) -> None:
    FAKE.answer(rec, answer)
    lines = [call[0][-1] for call in recorder.calls]
    assert lines == [part for line in typed for part in (line, "Enter")]


def test_fake_answer_empty(recorder: Recorder) -> None:
    from agentctl_core.kernel.errors import Refused

    with pytest.raises(Refused):
        FAKE.answer(REC, Answer())
    assert recorder.calls == []


@pytest.mark.parametrize("loc", [None, TmuxLoc("/tmp/x.sock")])
def test_no_pane(recorder: Recorder, loc: TmuxLoc | None) -> None:
    with pytest.raises(TmuxError):
        HARNESS.submit(Agent(key=REC.key, host="box1", kind="claude", tmux=loc), "x")
    assert recorder.calls == []
