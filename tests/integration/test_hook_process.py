"""The hook entry as the harness runs it: a process of its own."""

import json
import os
import subprocess
from pathlib import Path

from agentctl_core.agents.start import HOOK_ARGV
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.records import RecordStore
from agentctl_core.model.types import Agent

KEY = "fake-0a1b2c3d4e5f"


def test_a_hook_process_updates_the_record(tmp_path: Path) -> None:
    # The hook runs in the agent's directory: nothing in there may be imported.
    for name in ("json", "logging", "agentctl_core"):
        (tmp_path / f"{name}.py").write_text("raise SystemExit('taken from the project')")
    paths = Paths.from_env()
    paths.ensure()
    store = RecordStore(paths, host="box1", journal=Journal(paths.journal_dir))
    store.create(Agent(key=KEY, host="box1", kind="fake", state="working"))
    result = subprocess.run(
        [*HOOK_ARGV, "fake", "Stop"],
        input=json.dumps({"last_assistant_message": "reply: hi"}),
        env={**os.environ, "ACTL_AGENT": KEY},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    rec = store.get(KEY)
    assert (rec.state, rec.last_output) == ("done", "reply: hi")
