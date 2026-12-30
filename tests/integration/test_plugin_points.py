"""A plugin installed the way people install them brings a kind of timeline event, a kind of
notification and a channel, and nothing in the base changes for it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Event
from agentctl_core.testing import plugins
from agentctl_core.testing.web import PERSON

pytestmark = pytest.mark.integration

BODY = """
from agentctl_core.kernel.contrib import NotifyChannel, NotifyKind, Policy, Route, TimelineKind

FIELDS = {"type": "object", "properties": {"n": {"type": "integer"}}}
HELD = {}


def raise_note(request):
    from agentctl_core.web.http import Response

    return Response.json({"id": HELD["notify"].note("ping.beat", "Ping", "one beat")})


class Plugin:
    id = owner = "ping"

    def register(self, api):
        sent = api.store("sent")

        def send(note, target):
            row = [note["kind"], note["title"], target["device"]]
            sent.update(lambda data: {**data, "notes": [*data.get("notes", []), row]})

        add = api.points.contribute
        add("core.timeline_kinds", TimelineKind("x.ping.beat", FIELDS, glyph="P"))
        add("core.notify_kinds", NotifyKind("ping.beat", "Ping"))
        add("core.notify_channels", NotifyChannel("ping.log", send))
        owner = Policy(role="owner", body="none")
        add("core.routes", Route("POST", "/api/x/ping/raise", raise_note, owner))
        api.on_ready(lambda booted: HELD.update(notify=booted.services.get("core.notify", ">=1")))
"""


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    found = plugins.make_tree(tmp_path / "ping", "ping", body=BODY)
    assert plugins.contract(found) == []
    return found


def test_its_events_are_on_the_timeline(tree: Path, tmp_path: Path) -> None:
    home = plugins.home_with(tree, tmp_path / "home")
    paths = Paths.from_env({"ACTL_HOME": str(home)})
    data = {"n": 3, "words": "not in the schema"}
    Journal(paths.journal_dir).append(Event("x.ping.beat", data, None, iso(time.time()), "ping"))
    done = subprocess.run(
        [sys.executable, "-c", PERSON, "--json", "history", "--kinds", "x.ping.beat"],
        env=dict(os.environ) | {"ACTL_HOME": str(home)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    [found] = json.loads(done.stdout)["events"]
    assert found["kind"] == "x.ping.beat" and found["data"] == {"n": 3}


def test_its_kind_and_channel_carry_its_notes(tree: Path, tmp_path: Path) -> None:
    home = Paths.from_env({"ACTL_HOME": str(tmp_path / "served")})
    with plugins.fixture_server(tree, home=tmp_path / "served") as server:
        listed = server.session.get("/api/notify").json()
        assert "ping.beat" in [k["id"] for k in listed["kinds"]]
        assert "ping.log" in [c["id"] for c in listed["channels"]]
        raised = server.session.post("/api/x/ping/raise", {})
        assert raised.status == 200 and raised.json()["id"], raised.body
        store = JsonStore(home.plugin_state_dir / "ping" / "sent.json")
        assert store.read()["notes"] == [["ping.beat", "Ping", None]]
