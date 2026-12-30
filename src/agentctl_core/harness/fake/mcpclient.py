"""A minimal MCP client: start the server, shake hands, call one tool, stop it."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import signal
import subprocess
import threading
import time
from collections.abc import Mapping
from typing import IO, Any

TIMEOUT_S = 30.0
EXIT_S = 5.0


def call(
    server: Mapping[str, Any],
    name: str,
    arguments: Mapping[str, Any],
    *,
    timeout: float = TIMEOUT_S,
) -> dict[str, Any]:
    """The result of one tools/call; a failure of any kind is a result with `isError`."""
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            list(server["command"]),
            env={**os.environ, **server.get("env", {})},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, KeyError, ValueError) as error:
        return _failed(f"cannot start the server: {error}")
    lines: queue.Queue[bytes] = queue.Queue()
    threading.Thread(target=_read, args=(process.stdout, lines), daemon=True).start()
    try:
        client = {"name": "fake", "version": "1"}
        hello = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": client}
        _write(process, {"id": 1, "method": "initialize", "params": hello})
        _answer(lines, 1, deadline)
        _write(process, {"method": "notifications/initialized"})
        wanted = {"name": name, "arguments": dict(arguments)}
        _write(process, {"id": 2, "method": "tools/call", "params": wanted})
        return _answer(lines, 2, deadline)
    except (OSError, ValueError, RuntimeError) as error:
        return _failed(str(error))
    finally:
        _stop(process, deadline)


def _failed(text: str) -> dict[str, Any]:
    return {"isError": True, "content": [{"type": "text", "text": text}]}


def _read(stream: IO[bytes], lines: queue.Queue[bytes]) -> None:
    with contextlib.suppress(OSError, ValueError):
        for line in stream:
            lines.put(line)
    lines.put(b"")  # the server closed its output


def _write(process: subprocess.Popen, message: dict[str, Any]) -> None:
    process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
    process.stdin.flush()


def _answer(lines: queue.Queue[bytes], ident: int, deadline: float) -> dict[str, Any]:
    while True:
        try:
            line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            raise RuntimeError("the server did not answer in time") from None
        if not line:
            raise RuntimeError("the server ended without an answer")
        message = json.loads(line)
        if not isinstance(message, dict) or message.get("id") != ident:
            continue
        if "error" in message:
            raise RuntimeError(f"the server refused: {message['error'].get('message')}")
        return message["result"]


def _stop(process: subprocess.Popen, deadline: float) -> None:
    with contextlib.suppress(OSError):
        process.stdin.close()
    try:
        process.wait(max(0.0, min(EXIT_S, deadline - time.monotonic())))
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
