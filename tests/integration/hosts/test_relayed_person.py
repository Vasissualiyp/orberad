"""`actl node call` believes a person only when the request came over ssh: a process of the account
that hides where it runs cannot pass itself off as one."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import protocol
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

CALLER = "fake-000000000de0"  # who starts the agents here, and so may also end them
PERSON = {"surface": "web", "human": True, "agent": None, "role": "owner"}
SPAWNER = {"surface": "mcp", "human": False, "agent": f"box1/{CALLER}", "role": "owner"}

MANIFEST = """manifest = 1
id = "sample-rails"
name = "Sample rails"
version = "0.1.0"
description = "Node operations that ask for a person, for the tests of relayed requests."
license = "AGPL-3.0-or-later"

[requires]
core = ">=1.16,<2"

[entry]
python = "actl_sample_rails:contributor"
"""

PLUGIN = """from agentctl_core.agents import rails, records
from agentctl_core.hosts import protocol
from agentctl_core.kernel.contrib import NodeOp
from agentctl_core.kernel.errors import Refused


def person(payload):
    if not rails.person(protocol.actor_from(payload)):
        raise Refused("human_only", "only a person can do this")
    return {}


def publish(payload):
    rails.check(protocol.actor_from(payload), "outbox_publish", records.get(payload["ref"]))
    return {}


class Plugin:
    id = owner = "sample-rails"

    def register(self, api):
        api.points.contribute("core.node_ops", NodeOp("sample-rails.person", person))
        api.points.contribute("core.node_ops", NodeOp("sample-rails.publish", publish))


def contributor():
    return Plugin()
"""


def until(found: Callable[[], object], what: str) -> None:
    deadline = time.monotonic() + 30
    while not found():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.05)


def hidden(*argv: str, stdin: bytes = b"") -> str:
    """Run in a session of its own by a shell that ends at once: no kin and no agent's key."""
    Paths.from_env().state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = Paths.from_env().state_dir / f"hidden-{time.monotonic_ns()}"
    Path(f"{out}.in").write_bytes(stdin)
    command = shlex.join(argv)
    script = f"({command} <{out}.in >{out}.tmp 2>&1; mv {out}.tmp {out}) &"
    env = {k: v for k, v in os.environ.items() if k != "ACTL_AGENT"}
    subprocess.run(["sh", "-c", script], env=env, check=True, start_new_session=True)
    until(out.exists, "the hidden command")
    return out.read_text()


def node_call(op: str, actor: dict = PERSON, **payload: object) -> dict:
    body = protocol.request(op, {**payload, "actor": actor}, sender="box9")
    said = hidden(sys.executable, "-P", "-m", "agentctl_core", "node", "call", op, stdin=body)
    (line,) = [row for row in said.splitlines() if row.startswith("ACTL-NODE ")]
    return json.loads(line.split(" ", 2)[2])


def actl(*args: str) -> dict:
    done = subprocess.run(
        [sys.executable, "-P", "-m", "agentctl_core", *args, "--json"],
        env={**os.environ, "ACTL_AGENT": CALLER},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.fixture
def machine(tmp_path: Path, tmux_server):
    tree = tmp_path / "sample-rails"
    (tree / "src" / "actl_sample_rails").mkdir(parents=True)
    (tree / "plugin.toml").write_text(MANIFEST)
    (tree / "src" / "actl_sample_rails" / "__init__.py").write_text(PLUGIN)
    home = Paths.from_env().config_file.parent.parent
    plugins.home_with(tree, home)
    socket = json.dumps(str(tmux_server.socket))
    Paths.from_env().config_file.write_text(
        f"[tmux]\nsocket = {socket}\n[harness.fake]\nwork_s = 0.05\n"
    )
    assert hidden(
        sys.executable,
        "-P",
        "-c",
        "from agentctl_core.agents import rails; print(rails.inside_agent())",
    ).split() == ["None"], (
        "the hidden process is still seen as an agent: the test would say nothing"
    )

    def agent(prompt: str, state: str) -> SimpleNamespace:
        ref = actl("new", "-k", "fake", "-C", str(tmp_path), prompt)["card"]["ref"]
        until(lambda: records.get(ref).state == state, state)
        return records.get(ref)

    def asks() -> SimpleNamespace:
        return agent("/perm Bash", "needs_permission")

    def idle() -> SimpleNamespace:
        return agent("hello", "done")

    return SimpleNamespace(asks=asks, idle=idle)


def ref(rec) -> str:
    return f"box1/{rec.key}"


def refused(answer: dict, code: str = "human_only") -> None:
    assert not answer["ok"] and answer["error"]["code"] == code, answer


def act(action: str, rec, actor: dict = PERSON, **args: object) -> dict:
    return node_call("act", actor, action=action, ref=ref(rec), args=args)


def test_a_hidden_process_cannot_answer_a_prompt(machine) -> None:
    rec = machine.asks()
    answer = {"choice": "1", "label": "Yes"}
    refused(act("answer", rec, answer=answer, expect_since=rec.state_since))
    assert records.get(ref(rec)).state == "needs_permission"


def test_a_hidden_process_cannot_send_with_force(machine) -> None:
    rec = machine.asks()
    refused(act("send", rec, text="1", force=True))
    assert records.get(ref(rec)).state == "needs_permission"


def test_a_hidden_process_cannot_kill(machine) -> None:
    rec = machine.idle()
    refused(act("kill", rec))
    assert records.get(ref(rec)).state == "done"


def test_a_hidden_process_cannot_delete(machine) -> None:
    rec = machine.idle()
    actl("kill", ref(rec), "--yes")
    refused(act("delete", rec))
    assert records.get(ref(rec)).state == "dead"
    swept = node_call("delete_dead", refs=[ref(rec)], dry_run=False)["result"]["results"]
    assert [(row["deleted"], row["code"]) for row in swept] == [(False, "human_only")]
    assert records.get(ref(rec)).state == "dead"


def test_a_hidden_process_is_no_person_to_a_plugin(machine) -> None:
    rec = machine.idle()
    refused(node_call("sample-rails.publish", ref=ref(rec)))
    refused(node_call("sample-rails.person"))


def test_a_hidden_process_cannot_pass_as_the_agent_that_started_another(machine) -> None:
    rec = machine.idle()
    assert rec.spawned_by == SPAWNER["agent"]
    refused(act("kill", rec, SPAWNER), "inside_agent")
    refused(act("set_user_fields", rec, SPAWNER, fields={"name": "Other"}), "inside_agent")
    assert records.get(ref(rec)).state == "done"
    assert act("send", rec, SPAWNER, text="again")["ok"]  # what every agent may do
    actl("kill", ref(rec), "--yes")
    refused(act("delete", rec, SPAWNER), "inside_agent")
    swept = node_call("delete_dead", SPAWNER, refs=[ref(rec)], dry_run=False)["result"]["results"]
    assert [(row["deleted"], row["code"]) for row in swept] == [(False, "inside_agent")]
    assert "cannot tell which agent sent this" in swept[0]["why"]


def test_what_needs_no_person_still_works(machine, tmp_path: Path) -> None:
    rec = machine.idle()
    assert act("send", rec, text="again")["ok"]
    until(lambda: records.get(ref(rec)).state == "done", "the reply")
    assert act("set_user_fields", rec, fields={"seen_at": True, "mark": "done"})["ok"]
    assert records.get(ref(rec)).seen_at
    assert node_call("start", spec={"kind": "fake", "cwd": str(tmp_path)})["ok"]
    assert node_call("dump")["result"]["records"]
    assert node_call("peek", ref=ref(rec))["ok"]
    assert node_call("transcript", ref=ref(rec))["ok"]
