from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from agentctl_core.harness.opencode import HARNESS, hooks, inbox
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Agent, Answer, Permission, Question, QuestionPart

SID = "ses_0000demo"


class Plugin(FakeClock):
    """A clock whose sleeping is when the plugin does its work."""

    def __init__(self, run_dir: Path, reply: dict | None = None, take: bool = True) -> None:
        super().__init__()
        self.run_dir, self.reply, self.take, self.requests = run_dir, reply, take, []

    def sleep(self, s: float) -> None:
        super().sleep(s)
        for path in (self.run_dir / "oc-inbox").glob("*.json"):
            if not self.take:
                return
            assert path.stat().st_mode & 0o777 == 0o600
            request = json.loads(path.read_text())
            assert path.name == f"{request['id']}.json" and len(request["id"]) == 32
            self.requests.append((request["op"], request["args"]))
            path.unlink()
            if self.reply is not None:
                (self.run_dir / "oc-replies" / path.name).write_text(json.dumps(self.reply))


@pytest.fixture
def rec() -> Agent:
    run_dir = Paths.from_env().run_dir / "opencode-0123456789ab"
    for name in ("oc-inbox", "oc-replies"):
        (run_dir / name).mkdir(parents=True)
    return Agent(
        key="opencode-0123456789ab",
        host="box1",
        kind="opencode",
        session_id=SID,
        run_dir=str(run_dir),
    )


def plugin(rec: Agent, **options) -> Plugin:
    return Plugin(Path(rec.run_dir), **options)


def test_reply(rec: Agent) -> None:
    clock = plugin(rec, reply={"ok": True})
    inbox.request(rec, "permission.reply", {"sessionID": SID}, clock=clock)
    assert clock.requests == [("permission.reply", {"sessionID": SID})]
    assert not list(Path(rec.run_dir).rglob("*.json*"))


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"reply": {"ok": False, "error": "already answered"}}, "already answered"),
        ({"take": False}, "did not take"),
        ({"reply": None}, "did not take"),
    ],
)
def test_failures(rec: Agent, options: dict, message: str) -> None:
    with pytest.raises(HarnessError, match=message):
        inbox.request(rec, "permission.reply", {}, clock=plugin(rec, **options))
    assert not list(Path(rec.run_dir).rglob("*.json*"))


def test_run_dir_outside_the_state(rec: Agent, tmp_path: Path) -> None:
    for run_dir in (str(tmp_path), None, str(Paths.from_env().run_dir)):
        with pytest.raises(HarnessError, match="run directory"):
            inbox.request(replace(rec, run_dir=run_dir), "permission.reply", {})


def permission_rec(rec: Agent) -> Agent:
    permission = Permission(text="shell: ls", options=hooks.PERMISSION_OPTIONS, id="per_1")
    return replace(rec, state="needs_permission", permission=permission)


def test_answer_permission(rec: Agent, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = []
    monkeypatch.setattr(inbox, "request", lambda rec, op, args, **kw: sent.append((op, args)))
    asked = permission_rec(rec)
    HARNESS.answer(asked, Answer(choice="2", label="Allow  always"))
    args = {"sessionID": SID, "requestID": "per_1", "decision": "always"}
    assert sent == [("permission.reply", args)]
    with pytest.raises(Refused) as refused:
        HARNESS.answer(asked, Answer(choice="1", label="Allow always"))
    assert refused.value.code == "stale" and len(sent) == 1


def test_answer_form(rec: Agent, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = []
    monkeypatch.setattr(inbox, "request", lambda rec, op, args, **kw: sent.append((op, args)))
    options = hooks.PERMISSION_OPTIONS
    parts = (
        QuestionPart("q0", "one?", options=options),
        QuestionPart("q1", "many?", options=options, multi=True),
        QuestionPart("q2", "typed?", kind="text"),
        QuestionPart("q3", "how many?", kind="number", required=False),
        QuestionPart("q4", "left out", kind="text", required=False),
    )
    question = Question(kind="form", id="frm_1", parts=parts)
    asked = replace(rec, state="waiting_input", question=question)
    given = (
        {"key": "q0", "values": ["Allow once"]},
        {"key": "q1", "values": ["Reject", "always"], "text": "mine"},
        {"key": "q2", "text": "hello"},
        {"key": "q3", "text": "3"},
    )
    HARNESS.answer(asked, Answer(parts=given))
    fields = {"q0": "once", "q1": ["reject", "always", "mine"], "q2": "hello", "q3": 3}
    args = {"sessionID": SID, "formID": "frm_1", "answer": fields}
    assert sent == [("session.form.reply", args)]


@pytest.mark.parametrize(("kind", "code"), [("screen", "unsupported"), ("claude", "stale")])
def test_answer_other_questions(rec: Agent, kind: str, code: str) -> None:
    asked = replace(rec, state="waiting_input", question=Question(kind=kind, parts=()))
    with pytest.raises(Refused) as refused:
        HARNESS.answer(asked, Answer())
    assert refused.value.code == code


def test_a_subagents_prompt_is_answered_in_its_own_session(
    rec: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = []
    monkeypatch.setattr(inbox, "request", lambda rec, op, args, **kw: sent.append((op, args)))
    child = "ses_0000child"
    asked = {
        "sessionID": child,
        "id": "per_7",
        "action": "shell",
        "resources": ["ls"],
        "child": True,
    }
    patch = HARNESS.on_hook("permission.asked", asked, rec)
    waiting = replace(rec, state="needs_permission", **patch.fields)
    HARNESS.answer(waiting, Answer(choice="1", label="Allow once"))
    form = {"id": "frm_7", "sessionID": child, "fields": [{"key": "q0", "type": "string"}]}
    patch = HARNESS.on_hook("form.created", {"form": form, "child": True}, rec)
    waiting = replace(rec, state="waiting_input", **patch.fields)
    HARNESS.answer(waiting, Answer(parts=({"key": "q0", "text": "blue"},)))
    assert sent == [
        ("permission.reply", {"sessionID": child, "requestID": "per_7", "decision": "once"}),
        ("session.form.reply", {"sessionID": child, "formID": "frm_7", "answer": {"q0": "blue"}}),
    ]
