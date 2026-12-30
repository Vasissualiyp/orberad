"""The protocol, with two small tools and a fixed caller; the last tests use real processes."""

import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agentctl_core.kernel.contrib import McpTool
from agentctl_core.kernel.errors import RateLimited, Refused
from agentctl_core.mcp import server
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Actor, Agent
from agentctl_core.testing.agents import make_context

CALLER = Caller(Actor("mcp", agent="box1/fake-1"), "box1/fake-1", None)
MODERN_META = {server.META_VERSION: "2026-07-28", server.META_CAPS: {}}
TEXT = {"type": "object", "properties": {"mode": {"type": "string"}}, "additionalProperties": False}


def _echo(args, caller):
    mode = args.get("mode")
    if mode == "refuse":
        raise Refused("busy", "it is busy")
    if mode == "rate":
        raise RateLimited(7)
    if mode == "crash":
        raise KeyError("boom")
    return {"ref": caller.ref, "mode": mode}


def _block(args, caller):
    return {"woken": caller.cancelled.wait(30)}


def _server() -> server.Server:
    tools = [McpTool("x_echo", TEXT, _echo), McpTool("x_block", TEXT, _block)]
    return server.Server(tools, lambda: CALLER, version="9.9")


def _ask(method: str, params: dict | None = None, ident=1) -> dict:
    message = {"jsonrpc": "2.0", "id": ident, "method": method}
    return message if params is None else {**message, "params": params}


def _call(name: str = "x_echo", meta: dict | None = None, ident=1, **arguments) -> dict:
    params = {"name": name, "arguments": arguments}
    return _ask("tools/call", {**params, "_meta": meta} if meta else params, ident)


def _body(answer: dict) -> dict:
    return json.loads(answer["result"]["content"][0]["text"])


def _code(answer: dict) -> int:
    return answer["error"]["code"]


def test_initialize_echoes_supported_legacy_version() -> None:
    for version in server.LEGACY:
        result = _server().handle(_ask("initialize", {"protocolVersion": version}))["result"]
        assert result["protocolVersion"] == version
        # 2024-11-05 has no instructions yet
        wanted = None if version == "2024-11-05" else server.INSTRUCTIONS
        assert result.get("instructions") == wanted
    assert result["serverInfo"] == {"name": "actl", "version": "9.9"}
    assert result["capabilities"] == {"tools": {"listChanged": False}}


@pytest.mark.parametrize("version", ["2030-01-01", "2026-07-28", None, 3, []])
def test_initialize_unknown_version_gets_newest_legacy(version) -> None:
    result = _server().handle(_ask("initialize", {"protocolVersion": version}))["result"]
    assert result["protocolVersion"] == server.LEGACY[0]


def test_discover_shape() -> None:
    result = _server().handle(_ask("server/discover", {"_meta": MODERN_META}))["result"]
    assert result["resultType"] == "complete"
    assert result["supportedVersions"] == [*server.MODERN, *server.LEGACY]
    assert (result["ttlMs"], result["cacheScope"]) == (3_600_000, "public")
    assert result["_meta"][server.META_SERVER] == {"name": "actl", "version": "9.9"}
    assert _code(_server().handle(_ask("server/discover"))) == -32602


def test_modern_request_unsupported_version_32022_with_supported() -> None:
    meta = {**MODERN_META, server.META_VERSION: "2025-11-25"}
    answer = _server().handle(_ask("tools/list", {"_meta": meta}))
    assert _code(answer) == -32022
    supported = [*server.MODERN, *server.LEGACY]
    assert answer["error"]["data"] == {"supported": supported, "requested": "2025-11-25"}


def test_modern_request_without_caps_32602() -> None:
    meta = {server.META_VERSION: "2026-07-28"}
    assert _code(_server().handle(_ask("tools/list", {"_meta": meta}))) == -32602


def test_modern_results_have_result_type() -> None:
    listed = _server().handle(_ask("tools/list", {"_meta": MODERN_META}))["result"]
    assert listed["resultType"] == "complete" and listed["cacheScope"] == "public"
    for mode in ("", "refuse"):
        result = _server().handle(_call(meta=MODERN_META, mode=mode))["result"]
        assert result["resultType"] == "complete"
    legacy = _server().handle(_call())["result"]
    assert set(legacy) == {"content", "isError"}


@pytest.mark.parametrize("method", ["ping", "initialize"])
def test_methods_that_the_new_protocol_removed(method: str) -> None:
    assert _code(_server().handle(_ask(method, {"_meta": MODERN_META}))) == -32601


def test_parse_error_id_null() -> None:
    for line in (b"{nope\n", b"\xff\xfe\n", b"[" * 100_000 + b"\n"):
        out = io.BytesIO()
        _server().serve(io.BytesIO(line + b"  \n"), out)  # one answer, none for the blank line
        answer = json.loads(out.getvalue())
        assert answer["id"] is None and _code(answer) == -32700


def test_batch_answered_as_one_array() -> None:
    # 2025-03-26 allows batches; the revisions after it dropped them, so being lenient costs nothing
    notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    answers = _server().handle([_ask("ping", ident=1), notification, 5, _ask("nothing", ident=2)])
    assert [a["id"] for a in answers] == [1, None, 2]
    assert answers[0]["result"] == {} and [_code(a) for a in answers[1:]] == [-32600, -32601]
    assert _server().handle([notification]) is None
    assert _code(_server().handle([])) == -32600
    (line,) = _serve(json.dumps([_ask("ping", ident=7), _ask("ping", ident=8)]).encode() + b"\n")
    assert [a["id"] for a in line] == [7, 8]


def _serve(*lines: bytes) -> list[dict]:
    out = io.BytesIO()
    assert _server().serve(io.BytesIO(b"".join(lines)), out) == 0
    return [json.loads(line) for line in out.getvalue().splitlines()]


def _line(message: dict) -> bytes:
    return json.dumps(message).encode() + b"\n"


def test_line_over_1_mib_skipped_and_next_line_served() -> None:
    huge = b"x" * (3 * server.LINE_MAX) + b"\n"
    first, second = _serve(huge, _line(_ask("ping", ident=2)))
    assert _code(first) == -32700 and first["id"] is None
    assert second == {"jsonrpc": "2.0", "id": 2, "result": {}}
    padded = _line(_ask("ping"))[:-1].ljust(server.LINE_MAX) + b"\n"
    assert _serve(padded)[0]["result"] == {}


@pytest.mark.parametrize(
    "method", ["notifications/initialized", "notifications/cancelled", "tools/call", "nonsense"]
)
def test_notifications_get_no_answer(method: str) -> None:
    message = {"jsonrpc": "2.0", "method": method, "params": {"name": "x_echo"}}
    assert _server().handle(message) is None
    assert _serve(_line(message)) == []


def test_responses_ignored() -> None:
    assert _server().handle({"jsonrpc": "2.0", "id": 1, "result": {}}) is None
    assert _server().handle({"jsonrpc": "2.0", "id": 1, "error": {}}) is None


def test_bad_id_and_params() -> None:
    for ident in (True, None, 1.5, [1]):
        answer = _server().handle(_ask("ping", ident=ident))
        assert answer["id"] is None and _code(answer) == -32600
    assert _code(_server().handle(_ask("ping", [1]))) == -32602
    wrong = _server().handle({"jsonrpc": "1.0", "id": "a", "method": "ping"})
    assert wrong["id"] == "a" and _code(wrong) == -32600
    assert _code(_server().handle({"jsonrpc": "2.0", "id": 1, "method": 5})) == -32600
    assert _code(_server().handle("ping")) == -32600
    call = _ask("tools/call", {"name": "x_echo", "arguments": [1]})
    assert _code(_server().handle(call)) == -32602


def test_unknown_method_32601() -> None:
    assert _code(_server().handle(_ask("resources/list"))) == -32601


def test_unknown_tool_32602() -> None:
    for name in ("x_nope", None, ["x_echo"]):
        answer = _server().handle(_ask("tools/call", {"name": name}))
        assert _code(answer) == -32602 and answer["error"]["message"] == f"Unknown tool: {name}"


def test_schema_failure_is_tool_error() -> None:
    answer = _server().handle(_call(mode=3))
    assert answer["result"]["isError"] is True
    assert _body(answer) == {"error": "arguments.mode: must be string", "code": "bad_request"}


def test_actl_error_is_tool_error_with_code_and_retry_after() -> None:
    refused = _server().handle(_call(mode="refuse"))
    assert refused["result"]["isError"] and _body(refused) == {
        "error": "it is busy",
        "code": "busy",
    }
    limited = _body(_server().handle(_call(mode="rate")))
    assert limited["code"] == "rate" and limited["retry_after"] == 7


def test_handler_crash_is_internal_tool_error_and_server_lives(capsys) -> None:
    one = _server()
    assert _body(one.handle(_call(mode="crash"))) == {"error": "internal error", "code": "error"}
    assert "KeyError" in capsys.readouterr().err
    assert _body(one.handle(_call(mode="ok")))["mode"] == "ok"


def test_ping() -> None:
    assert _server().handle(_ask("ping", ident="p"))["result"] == {}


def test_tools_list_sorted_and_cursor_refused() -> None:
    listed = _server().handle(_ask("tools/list"))["result"]
    assert [t["name"] for t in listed["tools"]] == ["x_block", "x_echo"]
    assert set(listed["tools"][0]) == {"name", "description", "inputSchema"}
    assert _server().handle(_ask("tools/list", {"cursor": None}))["result"]
    assert _code(_server().handle(_ask("tools/list", {"cursor": "a"}))) == -32602


class _Pipes:
    """A server on two real pipes, served by a thread."""

    def __init__(self) -> None:
        (read, self._to), (self._from, write) = os.pipe(), os.pipe()
        self.out = os.fdopen(self._from, "rb")
        streams = os.fdopen(read, "rb"), os.fdopen(write, "wb")
        self.thread = threading.Thread(target=_server().serve, args=streams, daemon=True)
        self.thread.start()

    def send(self, message: dict) -> None:
        os.write(self._to, _line(message))

    def read(self) -> dict:
        return json.loads(self.out.readline())

    def close(self) -> None:
        os.close(self._to)
        self.thread.join(10)
        assert not self.thread.is_alive()


def test_a_running_call_blocks_nothing_and_can_be_cancelled() -> None:
    pipes = _Pipes()
    pipes.send(_call("x_block", ident="slow"))
    pipes.send(_ask("ping", ident="quick"))
    assert pipes.read()["id"] == "quick"
    cancel = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}}
    pipes.send({**cancel, "params": {"requestId": "slow"}})
    pipes.send(_call(ident="after", mode="ok"))
    assert pipes.read()["id"] == "after"
    pipes.send(_ask("ping", ident="last"))
    assert pipes.read()["id"] == "last"  # nothing for the cancelled call
    pipes.close()


def test_more_calls_than_slots_all_answer_and_eof_wakes_them() -> None:
    pipes = _Pipes()
    for number in range(server.PARALLEL + 3):
        pipes.send(_call("x_block", ident=number))
    pipes.send(_ask("ping", ident="quick"))
    assert pipes.read()["id"] == "quick"
    pipes.close()
    answers = [json.loads(line) for line in pipes.out.read().splitlines()]
    assert sorted(a["id"] for a in answers) == list(range(server.PARALLEL + 3))


RUN = "import sys; from agentctl_core.mcp import server; "
RUN += "sys.exit(server.main(sys.stdin.buffer, sys.stdout.buffer))"


def _process(*argv: str) -> subprocess.Popen:
    command = [sys.executable, "-P", *argv]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def test_eof_ends_the_process_while_a_wait_runs(tmp_path: Path) -> None:
    make_context(tmp_path).store.create(
        Agent(key="fake-000000000001", host="box1", kind="fake", state="working")
    )
    process = _process("-c", RUN)
    try:
        wait = {"refs": ["box1/fake-000000000001"], "timeout_s": 600}
        process.stdin.write(_line(_call("fleet_wait", **wait)))
        process.stdin.write(_line(_ask("ping", ident=2)))
        process.stdin.flush()
        assert json.loads(process.stdout.readline())["id"] == 2
        started = time.monotonic()
        process.stdin.close()
        assert process.wait(timeout=20) == 0
        assert time.monotonic() - started < 2.0
    finally:
        process.kill()
        process.wait()


def test_serve_over_real_pipes_until_eof() -> None:
    process = _process("-m", "agentctl_core", "mcp")
    hello = _ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
    lines = _line(hello) + _line(_ask("tools/list", ident=2))
    out, _ = process.communicate(lines, timeout=30)
    first, second = [json.loads(line) for line in out.splitlines()]
    assert first["result"]["protocolVersion"] == "2025-06-18"
    names = [tool["name"] for tool in second["result"]["tools"]]
    assert len(names) == 17 and all(name.startswith("fleet_") for name in names)
    assert process.returncode == 0


NOISY = """
import subprocess, sys
from agentctl_core.kernel.contrib import McpTool
from agentctl_core.mcp import cmd, identity, server, tools
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Actor

def noisy(args, caller):
    print("chatter from a plugin")
    subprocess.run(["echo", "chatter from a program"], check=True)
    return {"done": True}

tools.install([McpTool("x_noisy", {"type": "object"}, noisy)])
server.identity.caller = lambda: Caller(Actor("mcp", agent="unknown"), None, None)
sys.exit(cmd.Command.run(None, None))
"""


def test_only_protocol_reaches_stdout() -> None:
    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "x_noisy"}}
    done = subprocess.run(
        [sys.executable, "-c", NOISY],
        input=json.dumps(ask).encode() + b"\n",
        capture_output=True,
        timeout=30,
        check=True,
    )
    (line,) = done.stdout.splitlines()
    assert json.loads(line)["result"]["isError"] is False
    assert b"chatter from a plugin" in done.stderr and b"chatter from a program" in done.stderr
