"""The plugin of tests/sample_plugin, added the way people add one: a real server records its
event, delivers its note by every channel and obeys the switch of its kind. Nothing in the base
knows the plugin."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.testing import plugins, web
from agentctl_core.testing.fakepush import FakePush

pytestmark = pytest.mark.integration

TREE = Path(__file__).resolve().parents[1] / "sample_plugin"


def _given(path: Path) -> list[str]:
    """The titles of the plugin's own notes that its channel was handed."""
    return [title for kind, title in JsonStore(path).read()["notes"] if kind == "tally.ping"]


def _event(stream, name: str) -> dict:
    """The data of the next frame of the event stream with this name."""
    found = None
    while True:
        line = stream.readline().decode()
        assert line, "the stream ended"
        if line.startswith("event: "):
            found = line.split()[1]
        elif line.startswith("data: ") and found == name:
            return json.loads(line[6:])


def test_a_server_with_the_plugin(tmp_path: Path) -> None:
    home = plugins.home_with(TREE, tmp_path / "home")
    env = {"ACTL_HOME": str(home), "ACTL_PUSH_LOOPBACK": "1"}
    kept = Paths.from_env(env).plugin_state_dir / "tally" / "notes.json"
    with FakePush() as push, web.ServerProcess(env=env) as server:
        http = web.pair(server.url, server.pair_link)
        private, p256dh, auth = push.browser_keys()
        sub = {"endpoint": push.endpoint("t"), "keys": {"p256dh": p256dh, "auth": auth}}

        def post(path: str, body: dict) -> dict:
            reply = http.post(path, body)
            assert reply.status == 200, reply.body
            return reply.json()

        def count(n: int, ref: str = "box1/fake-one") -> None:
            post("/api/x/tally/count", {"ref": ref, "n": n})

        post("/api/notify/subscribe", {"subscription": sub})
        stream = http.stream("/api/events")
        try:
            count(3)
            frame = _event(stream, "notify")
        finally:
            stream.connection.close()
        assert (frame["kind"], frame["title"]) == ("tally.ping", "Counted to 3")

        [message] = push.received
        got = json.loads(push.decrypt(message["body"], private, auth))
        assert got["title"] == "Counted to 3"
        assert _given(kept) == ["Counted to 3"]

        found = http.get("/api/history?kinds=x.tally.count").json()
        assert [(e["kind"], e["data"]) for e in found["events"]] == [("x.tally.count", {"n": 3})]
        assert http.get("/api/history/lanes").json()["kinds"]["x.tally.count"] == "T"

        post("/api/notify/settings", {"settings": {"kinds": {"tally.ping": False}}})
        count(4, "box1/fake-two")  # another agent: not held back as a repeat of the first
        assert len(push.received) == 1
        assert _given(kept) == ["Counted to 3"]  # no device wants it: no channel gets it either
