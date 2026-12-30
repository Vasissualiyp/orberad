"""A real server process, a real tmux and the fake agent: a message goes in over HTTP and the
reply comes out of the event stream."""

import json
import time

import pytest

from agentctl_core.agents import records
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.testing import web


@pytest.fixture
def context(real_tmux_bin, monkeypatch):
    monkeypatch.setattr(records, "_current", None)  # built from this test's environment
    ctx = records.context()
    yield ctx
    ctx.tmux().kill_server()


class Events:
    def __init__(self, session, path):
        self.response = session.stream(path, timeout=10.0)
        assert self.response.status == 200

    def __iter__(self):
        lines = []
        while line := self.response.readline().decode():
            if line != "\n":
                lines.append(line.rstrip("\n"))
                continue
            fields = dict(row.split(": ", 1) for row in lines if ": " in row)
            lines = []
            if "event" in fields:
                yield fields.get("id"), fields["event"], json.loads(fields["data"])

    def close(self):
        self.response.connection.close()


def until(events, done, timeout=10.0):
    """Every frame up to the first one after which `done(frames)` holds."""
    frames = []
    deadline = time.monotonic() + timeout
    for frame in events:
        frames.append(frame)
        if done(frames):
            return frames
        assert time.monotonic() < deadline, frames
    raise AssertionError(f"the stream ended: {frames}")


def states(frames, ref):
    cards = (c for _, event, data in frames if event == "fleet" for c in data["upsert"])
    return [c["state"] for c in cards if c["ref"] == ref]


def turns(frames):
    return [t for _, event, data in frames if event == "turns" for t in data["turns"]]


def test_send_and_watch(context, tmp_path):
    from agentctl_core import agents

    spec = StartSpec(kind="fake", cwd=str(tmp_path), actor=Actor("cli", human=True))
    rec = agents.start(spec)
    ref = f"box1/{rec.key}"
    with web.ServerProcess() as server:
        http = web.pair(server.url, server.pair_link)
        events = Events(http, f"/api/events?watch={ref}&tab=t")
        frames = until(events, lambda f: any(e == "turns" for _, e, _ in f))
        assert [e for _, e, _ in frames] == ["hello", "fleet", "turns"]

        def idle(found):
            return "idle" in states(found, ref)

        until_idle = frames if idle(frames) else frames + until(events, idle)
        reply = http.post(f"/api/agents/{ref}/send", {"text": "hello"})
        assert reply.status == 200, reply.body

        def replied(found):
            said = any("reply: hello" in t["text"] for t in turns(found))
            return said and "done" in states(found, ref)

        frames = until(events, replied)
        seen = states(until_idle + frames, ref)
        assert seen.index("working") < seen.index("done")
        assert any(t["html"] == "<p>reply: hello</p>" for t in turns(frames))
        last = [ident for ident, _, _ in frames if ident][-1]
        first_ids = {t["id"] for t in turns(frames)}
        events.close()

        reply = http.post(f"/api/agents/{ref}/send", {"text": "again"})
        assert reply.status == 200, reply.body
        events = Events(http, f"/api/events?watch={ref}&tab=t&lastEventId={last}")
        more = until(events, lambda f: any("reply: again" in t["text"] for t in turns(f)))
        events.close()
        assert "reset" not in [e for _, e, _ in more] and "hello" not in [e for _, e, _ in more]
        again = [t["id"] for t in turns(more)]
        assert len(set(again)) == len(again) and not first_ids & set(again)
