"""`/tool NAME JSON` of the fake agent, and the small MCP client behind it."""

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from orberad.harness.fake import HARNESS, agent, log, mcpclient
from orberad.model.types import LaunchSpec

SERVER = {"name": "orberad", "command": ["orberad", "mcp"], "env": {}}

SCRIPT = """
import json, os, sys
for line in sys.stdin:
    message = json.loads(line)
    if sys.argv[1] == "silent":
        open(sys.argv[2], "w").write(str(os.getpid()))
        continue
    if "id" not in message:
        continue
    reply = {"jsonrpc": "2.0", "id": message["id"], "result": {}}
    if message["method"] == "tools/call":
        text = json.dumps([message["params"], os.environ.get("EXTRA")])
        reply["result"] = {"isError": False, "content": [{"type": "text", "text": text}]}
        if sys.argv[1] == "refuse":
            reply = {"jsonrpc": "2.0", "id": 2, "error": {"code": -32602, "message": "no tool"}}
        if sys.argv[1] == "crash":
            sys.exit(1)
    print(json.dumps(reply), flush=True)
"""


def _spec(tmp_path: Path, mcp: dict | None) -> LaunchSpec:
    return LaunchSpec(
        key="fake-0123456789ab",
        ref="box1/fake-0123456789ab",
        kind="fake",
        cwd=str(tmp_path),
        run_dir=str(tmp_path),
        hook_argv=("true",),
        mcp=mcp,
    )


def test_launch_passes_mcp(tmp_path: Path) -> None:
    argv = HARNESS.launch(_spec(tmp_path, SERVER)).argv
    assert json.loads(argv[argv.index("--mcp") + 1]) == SERVER
    assert "--mcp" not in HARNESS.launch(_spec(tmp_path, None)).argv
    options = agent.parse_args(list(argv[argv.index("--key") :]))
    assert json.loads(options.mcp) == SERVER


def _agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mcp: dict | None) -> agent.FakeAgent:
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(fileno=lambda: 0))
    argv = ["--key", "fake-1", "--hook", '["true"]', "--log", str(tmp_path / "fake.jsonl")]
    argv += ["--mcp", json.dumps(mcp)] if mcp else []
    return agent.FakeAgent(agent.parse_args(argv))


def _last(tmp_path: Path) -> str:
    return log.read(str(tmp_path / "fake.jsonl"))[0][-1].data["text"]


def test_tool_message_calls_client_and_replies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []

    def call(server, name, arguments):
        asked.append((server, name, arguments))
        return {"content": [{"type": "text", "text": "y" * 3000}]}

    monkeypatch.setattr(mcpclient, "call", call)
    one = _agent(tmp_path, monkeypatch, SERVER)
    one.handle('/tool fleet_list {"all": true}')
    assert asked == [(SERVER, "fleet_list", {"all": True})]
    assert _last(tmp_path) == "tool fleet_list: " + "y" * 2000
    one.handle("/tool fleet_groups")
    assert asked[1][1:] == ("fleet_groups", {})
    for bad in ("/tool fleet_list {nope", "/tool fleet_list [1]"):
        one.handle(bad)
        assert _last(tmp_path) == "tool error: the arguments are not a JSON object"
    assert len(asked) == 2


def test_no_server_reply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _agent(tmp_path, monkeypatch, None).handle("/tool fleet_list {}")
    assert _last(tmp_path) == "tool error: no MCP server"


def _script(tmp_path: Path, mode: str) -> dict:
    path = tmp_path / "server.py"
    path.write_text(SCRIPT)
    command = [sys.executable, "-P", str(path), mode, str(tmp_path / "pid")]
    return {"name": "t", "command": command, "env": {"EXTRA": "yes"}}


def test_client_against_a_tiny_server_script(tmp_path: Path) -> None:
    result = mcpclient.call(_script(tmp_path, "ok"), "fleet_list", {"all": True})
    params, extra = json.loads(result["content"][0]["text"])
    assert params == {"name": "fleet_list", "arguments": {"all": True}} and extra == "yes"
    for mode, words in (("refuse", "no tool"), ("crash", "without an answer")):
        result = mcpclient.call(_script(tmp_path, mode), "x", {})
        assert result["isError"] and words in result["content"][0]["text"]
    missing = mcpclient.call({"command": [str(tmp_path / "nothing")]}, "x", {})
    assert missing["isError"]


def test_client_timeout_bounded(tmp_path: Path) -> None:
    started = time.monotonic()
    result = mcpclient.call(_script(tmp_path, "silent"), "x", {}, timeout=1.0)
    assert time.monotonic() - started < 10
    assert result["isError"] and "in time" in result["content"][0]["text"]
    pid = int((tmp_path / "pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_a_stamped_message_runs_the_script_after_its_stamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []
    monkeypatch.setattr(mcpclient, "call", lambda *call: asked.append(call) or {"content": []})
    one = _agent(tmp_path, monkeypatch, SERVER)
    one.handle('[orberad-message from=box1/fake-2 hop=1/3]\n/tool fleet_list {"all": true}')
    assert asked == [(SERVER, "fleet_list", {"all": True})]
    rows = [r.data["text"] for r in log.read(str(tmp_path / "fake.jsonl"))[0]]
    assert rows[0].startswith("[orberad-message from=box1/fake-2 hop=1/3]\n")  # kept as it came
    one.handle("[orberad-message from=box1/fake-2 hop=1/3] /tool fleet_list {}")  # not a stamp line
    assert len(asked) == 1
