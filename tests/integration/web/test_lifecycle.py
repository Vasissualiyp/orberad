"""`orberad web serve` as a real process: start, stop, a second server, a busy port."""

from __future__ import annotations

import json
import os
import signal
import socket
import time

import pytest

from orberad.kernel.paths import Paths
from orberad.testing.web import PERSON, ServerProcess, free_port, pair


def _state() -> dict:
    return json.loads((Paths.from_env().state_dir / "web.json").read_text())


def test_the_json_line_and_web_json() -> None:
    with ServerProcess() as server:
        assert server.url == f"http://127.0.0.1:{server.port}/"
        assert server.line["pid"] == server.process.pid
        assert server.pair_link.startswith(f"{server.url}login#pair=")
        found = _state()
        assert found["pid"] == server.process.pid and found["urls"] == [server.url]
        assert found["fixture"] is False and found["epoch"] and found["started"]
        assert {"id", "owner", "status", "reason"} <= set(found["boot"][0])
        assert "core.web" in {entry["id"] for entry in found["boot"]}
        assert "device-sweep" in {worker["id"] for worker in found["workers"]}
    assert not (Paths.from_env().state_dir / "web.json").exists()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_a_signal_ends_streams_and_the_server_within_3_s(sig: int) -> None:
    with ServerProcess() as server:
        session = pair(server.url, server.pair_link)
        streams = [session.stream("/api/events") for _ in range(3)]
        assert [stream.status for stream in streams] == [200] * 3
        started = time.monotonic()
        assert server.stop(sig) == 0
        assert time.monotonic() - started < 3
        for stream in streams:
            stream.read()  # ends cleanly
            stream.connection.close()
    assert not (Paths.from_env().state_dir / "web.json").exists()
    assert "Traceback" not in server.stderr
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1", server.port)) != 0


def test_a_port_in_use_is_one_line_and_exit_1() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        server = ServerProcess(port=port, wait=False)
        assert server.wait(20) == 1
    assert server.stderr == (
        f"orberad: cannot listen on 127.0.0.1:{port}: address already in use (use --port)\n"
    )
    assert server.out == []


def test_a_second_server_names_the_first() -> None:
    with ServerProcess() as first:
        second = ServerProcess(wait=False)
        assert second.wait(20) == 1
        assert second.stderr == (
            "orberad: a server for this home is already running at "
            f"{first.url} (pid {first.process.pid})\n"
        )
        assert _state()["pid"] == first.process.pid


def test_a_killed_server_does_not_block_the_next() -> None:
    first = ServerProcess()
    first.stop(signal.SIGKILL)
    assert _state()["pid"] == first.process.pid  # left behind
    with ServerProcess() as second:
        assert _state()["pid"] == second.process.pid
    assert "already running" not in second.logs


def test_an_address_beyond_this_machine_is_refused() -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text('[[web.listen]]\naddress = "192.0.2.10:8790"\n')
    server = ServerProcess(wait=False)
    assert server.wait(20) == 2
    assert server.stderr.startswith(
        "orberad: refusing to start: this server would be reachable from your local network"
        " (192.0.2.10:8790)."
    )


def test_a_port_of_zero_is_reported_as_the_real_one() -> None:
    with ServerProcess(port=0) as server:
        assert server.url.startswith("http://127.0.0.1:") and not server.url.endswith(":0/")
        assert os.environ["ORBERAD_HOME"]


def test_the_banner_for_people() -> None:
    import subprocess
    import sys

    port = free_port()
    command = [sys.executable, "-P", "-c", PERSON, "web", "serve", "--port", str(port)]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        first = process.stdout.readline().decode()
        second = process.stdout.readline().decode()
    finally:
        process.send_signal(signal.SIGTERM)
        assert process.wait(10) == 0
        rest = process.stdout.read().decode()
        process.stdout.close()
    assert first == f"orberad web: serving http://127.0.0.1:{port}/ (pid {process.pid})\n"
    assert second.startswith(f"Pair a browser: http://127.0.0.1:{port}/login#pair=")
    assert "█" not in rest  # no QR code when the output is not a terminal
