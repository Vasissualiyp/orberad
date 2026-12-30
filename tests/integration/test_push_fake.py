"""A real server, a real tmux, fake agents and a push service on loopback: an agent asks a
question and one encrypted message arrives."""

import json
import time

import pytest

from agentctl_core.agents import records
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.testing import web
from agentctl_core.testing.fakepush import FakePush


@pytest.fixture
def context(real_tmux_bin, monkeypatch):
    monkeypatch.setattr(records, "_current", None)  # built from this test's environment
    ctx = records.context()
    yield ctx
    ctx.tmux().kill_server()


def until(done, timeout=20.0):
    deadline = time.monotonic() + timeout
    while not (found := done()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return found


def start(context, tmp_path, name):
    from agentctl_core import agents

    spec = StartSpec(kind="fake", cwd=str(tmp_path), name=name, actor=Actor("cli", human=True))
    rec = agents.start(spec)
    until(lambda: context.store.get(rec.key).state == "idle")
    return f"box1/{rec.key}"


def test_a_question_is_pushed(context, tmp_path):
    refs = [start(context, tmp_path, name) for name in ("alice-one", "alice-two", "alice-three")]
    with FakePush() as push, web.ServerProcess(env={"ACTL_PUSH_LOOPBACK": "1"}) as server:
        http = web.pair(server.url, server.pair_link)
        private, p256dh, auth = push.browser_keys()
        sub = {"endpoint": push.endpoint("t"), "keys": {"p256dh": p256dh, "auth": auth}}

        def post(path, body):
            reply = http.post(path, body)
            assert reply.status == 200, reply.body
            return reply.json()

        def message(number):
            until(lambda: len(push.received) >= number)
            body = push.received[number - 1]["body"]
            return json.loads(push.decrypt(body, private, auth))

        def ask(ref):
            post(f"/api/agents/{ref}/send", {"text": "/ask Use password=hunter2?|Yes|No"})

        post("/api/notify/subscribe", {"subscription": sub})
        # the server's worker takes its first look; a state it starts with is never sent
        until(lambda: "notify" in server_workers(context))
        ask(refs[0])
        first = message(1)
        assert set(first) == {
            "v", "id", "kind", "title", "text", "url", "tag", "since", "count", "actions"
        }  # fmt: skip
        assert first["kind"] == "question" and first["title"] == "alice-one asked a question"
        assert first["actions"] == ["open", "reply"]
        assert "hunter2" not in json.dumps(first)
        assert push.received[0]["headers"]["content-encoding"] == "aes128gcm"

        post(f"/api/agents/{refs[0]}/label", {"label": "same state"})
        post("/api/notify/settings", {"settings": {"show_text": True}})
        ask(refs[1])
        second = message(2)
        assert second["title"] == "alice-two asked a question"  # nothing again for the first
        assert "redacted" in second["detail"] and "hunter2" not in second["detail"]

        push.status = 410
        ask(refs[2])
        message(3)
        until(lambda: not http.get("/api/notify").json()["subscribed"])
        assert len(push.received) == 3


def server_workers(context):
    """The ids of the server's workers that are running."""
    found = json.loads((context.paths.state_dir / "web.json").read_text())
    return {w["id"] for w in found.get("workers", ()) if w["state"] == "running"}
