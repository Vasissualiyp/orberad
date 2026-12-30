import json
from types import SimpleNamespace

from agentctl_core.kernel.contrib import Policy
from agentctl_core.testing.web import exchange
from agentctl_core.web.http import Response
from agentctl_core.web.pipeline import audit


def _lines(ex) -> list[dict]:
    return ex.app.audit.tail()


def _exchange(policy: Policy, **fields):
    ex = exchange("POST", policy=policy, params={"ref": "box1/fake-1"})
    ex.admitted, ex.client = True, "127.0.0.1"
    ex.device = SimpleNamespace(id="abcd1234", name="phone")
    for name, value in fields.items():
        setattr(ex, name, value)
    return ex


def test_one_line_with_result_code_and_target() -> None:
    ex = _exchange(Policy(audit="agent.send"), json={"text": "x" * 500, "token": "s3cret"})
    audit.stage(ex, Response.error(409, "moved", "stale"))
    [line] = _lines(ex)
    assert (line["action"], line["result"], line["code"], line["target"]) == (
        "agent.send",
        "error",
        "stale",
        "box1/fake-1",
    )
    assert len(line["args"]["text"]) == 200
    assert "s3cret" not in json.dumps(line)
    assert line["device_name"] == "phone" and line["address"] == "127.0.0.1"


def test_results() -> None:
    ex = _exchange(Policy(audit="a"))
    for status in (200, 403, 429, 500):
        audit.stage(ex, Response(status, b"{}"))
    assert [line["result"] for line in _lines(ex)] == ["ok", "denied", "denied", "error"]


def test_nothing_without_an_audit_action_or_before_the_request_was_admitted() -> None:
    ex = _exchange(Policy())
    audit.stage(ex, Response())
    ex = _exchange(Policy(audit="a"), admitted=False)
    audit.stage(ex, Response())
    assert _lines(ex) == []


def test_a_raw_body_is_never_written() -> None:
    ex = _exchange(Policy(audit="agent.upload", body="stream"), data=b"raw-bytes")
    audit.stage(ex, Response())
    assert "raw-bytes" not in json.dumps(_lines(ex))


def test_audit_text_false_keeps_names_ids_and_lengths() -> None:
    body = {"title": "Secret plan", "task": "t101", "n": 3, "tags": ["a", "b"], "x": None}
    ex = _exchange(Policy(audit="planner.task", audit_text=False), json=body)
    audit.stage(ex, Response())
    [line] = _lines(ex)
    assert line["args"] == {
        "title": "<11 characters>",
        "task": "t101",
        "n": 3,
        "tags": "<2 items>",
        "x": None,
    }
