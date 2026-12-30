"""The other machine for real: an sshd in a rootless podman container, set up and used with
`orberad`.

Building the image fetches from the network, which is why `scripts/check full` leaves this out;
`scripts/check container` runs it. Only a throwaway key and known_hosts are used, never ~/.ssh."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest

pytestmark = pytest.mark.container

HERE = Path(__file__).resolve().parent
# Taken at import, before the test isolation: podman keeps its images under the real home, and
# the isolation puts failing stubs of ssh first on PATH.
OUTSIDE = dict(os.environ)
PODMAN = shutil.which("podman")
SSH = shutil.which("ssh")
KEYGEN = shutil.which("ssh-keygen")
REQUIRED = OUTSIDE.get("ORBERAD_CONTAINER_REQUIRED") == "1"


def unavailable(reason: str) -> NoReturn:
    first = next((line for line in reason.splitlines() if line.strip()), "no reason given")
    if REQUIRED:
        pytest.fail(f"the container test cannot run: {first}", pytrace=False)
    pytest.skip(first)


def run(*argv: str, input: str | None = None, timeout: float = 60.0) -> str:
    """A podman or ssh-keygen command with the caller's own environment; its output."""
    done = subprocess.run(
        list(argv),
        env=OUTSIDE,
        input=input,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if done.returncode != 0:
        unavailable(f"{Path(argv[0]).name} {argv[1]}: {done.stderr.strip()[-300:]}")
    return done.stdout.strip()


def image() -> str:
    digest = hashlib.sha256((HERE / "Containerfile").read_bytes()).hexdigest()
    tag = f"localhost/orberad-test-sshd:{digest[:12]}"
    exists = subprocess.run([PODMAN, "image", "exists", tag], env=OUTSIDE, check=False, timeout=60)
    if exists.returncode != 0:
        run(PODMAN, "build", "-t", tag, str(HERE), timeout=600)
    return tag


@pytest.fixture
def box2(tmp_path: Path) -> Iterator[dict[str, str]]:
    """A running container known to box1 as box2; yields box1's environment."""
    if not (PODMAN and SSH and KEYGEN):
        unavailable("podman, ssh and ssh-keygen are needed")
    # the machine calls itself what box1 calls it
    ident = run(PODMAN, "run", "-d", "--rm", "--hostname", "box2", "-p", "127.0.0.1::22", image())
    try:
        yield box1(tmp_path, ident)
    finally:
        stop = [PODMAN, "stop", "-t", "1", ident]
        subprocess.run(stop, env=OUTSIDE, capture_output=True, check=False, timeout=60)


def box1(tmp: Path, ident: str) -> dict[str, str]:
    port = run(PODMAN, "port", ident, "22").splitlines()[0].rsplit(":", 1)[1]
    key = tmp / "key"
    run(KEYGEN, "-q", "-t", "ed25519", "-N", "", "-f", str(key))
    install = (
        "mkdir -p ~alice/.ssh && cat > ~alice/.ssh/authorized_keys && chown -R alice ~alice/.ssh"
        " && chmod 700 ~alice/.ssh && chmod 600 ~alice/.ssh/authorized_keys"
    )
    public = Path(f"{key}.pub").read_text()
    run(PODMAN, "exec", "-i", ident, "sh", "-c", install, input=public)
    # the host key comes over podman, not over the network, so the first call can check it
    host_key = run(PODMAN, "exec", ident, "cat", "/etc/ssh/ssh_host_ed25519_key.pub")
    known = tmp / "known_hosts"
    known.write_text(f"[127.0.0.1]:{port} {host_key}\n")
    options = {
        "HostName": "127.0.0.1",
        "Port": port,
        "User": "alice",
        "IdentityFile": f'"{key}"',  # quoted: a path may hold spaces
        "IdentitiesOnly": "yes",
        "IdentityAgent": "none",
        "UserKnownHostsFile": f'"{known}"',
        "GlobalKnownHostsFile": "/dev/null",
        "StrictHostKeyChecking": "yes",
        "BatchMode": "yes",
        "ControlMaster": "no",
    }
    config = tmp / "ssh_config"
    config.write_text("Host box2\n" + "".join(f"  {k} {v}\n" for k, v in options.items()))
    program = tmp / "ssh"
    program.write_text(f'#!/bin/sh\nexec {shlex.quote(SSH)} -F {shlex.quote(str(config))} "$@"\n')
    program.chmod(0o755)
    wait_for_sshd(str(program))

    (tmp / "orberad" / "config").mkdir(parents=True, exist_ok=True)
    (tmp / "orberad" / "config" / "config.toml").write_text('[[hosts]]\nname = "box2"\n')
    own = {"ORBERAD_SSH_BIN": str(program), "ORBERAD_AGENT": "fake-000000000de0"}
    return {**os.environ, **own}  # the isolated ORBERAD_HOME, HOME and name box1


def wait_for_sshd(program: str) -> None:
    deadline = time.monotonic() + 30
    while True:
        probe = [program, "box2", "true"]
        done = subprocess.run(
            probe, env=OUTSIDE, capture_output=True, text=True, check=False, timeout=30
        )
        if done.returncode == 0:
            return
        if time.monotonic() >= deadline:
            unavailable(f"sshd does not answer: {done.stderr.strip()}")
        time.sleep(0.2)


@pytest.mark.timeout(900)  # the first run builds the image
def test_a_machine_over_a_real_sshd(box2: dict[str, str]) -> None:
    def ran(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-P", "-m", "orberad", *args],
            env=box2,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )

    def orberad(*args: str) -> str:
        done = ran(*args)
        assert done.returncode == 0, f"orberad {' '.join(args)}: {done.stderr.strip()}"
        return done.stdout

    def data(*args: str) -> Any:
        return json.loads(orberad(*args, "--json"))

    def shows(ref: str, text: str) -> None:
        deadline = time.monotonic() + 60
        while text not in (pane := data("peek", ref)["text"]):
            assert time.monotonic() < deadline, f"no {text!r} in:\n{pane}"
            time.sleep(0.2)

    assert "installed at .local/share/orberad/node.pyz" in orberad(
        "hosts", "setup", "box2", "--yes"
    )
    assert data("hosts", "check", "box2")["info"]["python"].startswith("3.11.")
    # rootless podman is a user namespace: root's sshd proves nothing there, so box2 does not
    # believe which agent asks until its own config says so
    first = data("new", "--host", "box2", "-k", "fake", "first")["card"]["ref"]
    refused = ran("kill", first, "--yes")
    assert refused.returncode != 0 and "in a user namespace of its own" in refused.stderr
    accept = (
        "mkdir -p .config/orberad && printf '[fleet]\\naccept_relayed_people = true\\n'"
        " > .config/orberad/config.toml"
    )
    run(box2["ORBERAD_SSH_BIN"], "box2", accept)

    card = data("new", "--host", "box2", "-k", "fake", "hello")["card"]
    ref = card["ref"]
    assert ref.startswith("box2/")
    assert card["name"] not in ("", "agent")  # the word lists travel in the node archive
    shows(ref, "reply: hello")
    orberad("send", ref, "again")  # from an agent: stamped once, here, and not again over there
    stamp = "[orberad-message from=unknown hop=1/3]"
    shows(ref, f"reply: {stamp}\nagain")
    assert data("peek", ref)["text"].count("orberad-message") == 2  # what was typed, and the reply
    orberad("kill", ref, "--yes")
    states = {c["ref"]: c["state"] for c in data("ls", "-a", "--host", "box2")["cards"]}
    assert states[ref] == "dead"
