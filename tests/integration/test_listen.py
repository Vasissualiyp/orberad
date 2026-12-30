"""A note asked for as soon as a server has started reaches its channels: the journal tailer and
the notification service listen before any plugin's worker runs."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from agentctl_core.testing import plugins

# What listens is made slow to get going, as on a loaded machine: in the workers' threads, and with
# SEEN in the main thread too, where the note then comes from who first sees that a server runs.
BODY = """
import threading
import time
from pathlib import Path

from agentctl_core.kernel.contrib import NotifyChannel, NotifyKind, Worker
from agentctl_core.model.types import Event


def slowed(made):
    def init(self, *args, **kwargs):
        if SEEN or threading.current_thread() is not threading.main_thread():
            time.sleep(1)
        made(self, *args, **kwargs)

    return init


class Plugin:
    id = owner = "demo"

    def register(self, api):
        from agentctl_core.kernel.journal import Tailer
        from agentctl_core.notify.store import PushStore

        Tailer.__init__ = slowed(Tailer.__init__)
        PushStore.__init__ = slowed(PushStore.__init__)
        out = Path(api.paths.state_dir) / "heard.txt"

        def heard(note, target):
            with out.open("a") as handle:
                handle.write(note["title"] + chr(10))

        def watch():
            while not (api.paths.state_dir / "web.json").exists():
                time.sleep(0.01)
            say(threading.Event())

        def say(stop):
            api.journal().append(Event("notify.request", {"kind": "demo.ping", "title": "Up"}))
            stop.wait()

        api.points.contribute("core.notify_kinds", NotifyKind("demo.ping", "Ping"))
        api.points.contribute("core.notify_channels", NotifyChannel("demo.file", heard))
        if SEEN:
            api.on_ready(lambda booted: threading.Thread(target=watch, daemon=True).start())
        else:
            api.points.contribute("core.workers", Worker("demo.say", say))
"""


@pytest.mark.parametrize("seen", [False, True], ids=["by a worker", "by who sees it run"])
def test_a_note_asked_for_at_the_start_of_a_server_is_delivered_once(
    tmp_path: Path, seen: bool
) -> None:
    tree = plugins.make_tree(tmp_path / "t", "demo", body=f"SEEN = {seen}\n{BODY}")
    with plugins.fixture_server(tree, home=tmp_path / "actl"):
        out = tmp_path / "actl" / "state" / "heard.txt"
        end = time.monotonic() + 15
        heard: list[str] = []
        while "Up" not in heard and time.monotonic() < end:
            time.sleep(0.05)
            heard = out.read_text().splitlines() if out.exists() else []
        assert heard.count("Up") == 1, heard
