"""`actl web login` as separate processes, beside a running server.

The tests may themselves run inside an agent, which `actl` would see among the parents of the
process. So a person's command is started through a shim that looks no further than ACTL_AGENT.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

import pytest

from agentctl_core.auth import totp
from agentctl_core.auth.stepup import StepUp
from agentctl_core.kernel.clock import SystemClock
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.web import HttpSession, ServerProcess, pair

GOOD = "violet kettle harbour 7"
OTHER = "amber lantern meadow 9"
PERSON = (
    "import sys\n"
    "from agentctl_core.agents import rails\n"
    "rails._under_harness = lambda pid, proc: False\n"
    "from agentctl_core.entry import main\n"
    "sys.exit(main(sys.argv[1:]))\n"
)
CHANGES = (
    ["add", "password", "--password-stdin"],
    ["add", "totp"],
    ["add", "tailscale", "--me"],
    ["add", "identity", "sample-sso", "x"],
    ["remove", "password"],
    ["remove", "totp"],
    ["remove", "passkey", "0"],
    ["remove", "tailscale", "1"],
    ["remove", "identity", "sample-sso", "x"],
    ["recovery"],
    ["unblock", "--all"],
    ["code"],
)


def _command(*argv: str) -> list[str]:
    return [sys.executable, "-P", "-c", PERSON, "web", "login", *argv]


def login(*argv: str, stdin: str = "", expect: int = 0, **env: str) -> str:
    done = subprocess.run(
        _command(*argv),
        input=stdin,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == expect, f"{argv}: {done.returncode}\n{done.stdout}\n{done.stderr}"
    return done.stdout if expect == 0 else done.stderr


def answer(*argv: str, stdin: str = "") -> Any:
    return json.loads(login(*argv, "--json", stdin=stdin).strip().splitlines()[-1])


def add_with_totp() -> tuple[str, list[str]]:
    """Set a password and an authenticator code as a person does: read the secret, type the
    code the app would show. Returns (secret, recovery codes)."""
    process = subprocess.Popen(
        _command("add", "password", "--totp", "--password-stdin"),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert process.stdin and process.stdout
    try:
        process.stdin.write((GOOD + "\n").encode())
        process.stdin.flush()
        said = ""
        while "Code from the app: " not in said:
            part = os.read(process.stdout.fileno(), 4096).decode()
            assert part, f"the command ended early:\n{said}"
            said += part
        secret = said.split("type the secret: ")[1].splitlines()[0].replace(" ", "")
        code = totp.at(secret, int(SystemClock().now() // totp.PERIOD))
        rest, _ = process.communicate((code + "\n").encode(), timeout=60)
    finally:
        process.kill()
        process.wait()
    assert process.returncode == 0, rest.decode()
    text = rest.decode()
    assert "Password and authenticator code are on." in text
    return secret, text.split("shown only now):\n")[1].split()[:10]


def configure(text: str) -> None:
    paths = Paths.from_env()
    paths.ensure()
    paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(text)


PUBLIC = '[web]\npublic_url = "https://agents.example.com"\n'


@pytest.mark.parametrize("argv", CHANGES, ids=" ".join)
def test_an_agent_is_refused_every_change(argv: list[str]) -> None:
    said = login(*argv, stdin=GOOD + "\n", expect=3, ACTL_AGENT="fake-000000000001")
    assert "an agent cannot do this; ask the person" in said
    assert not (Paths.from_env().auth_dir / "password.json").exists()


def test_an_agent_may_list() -> None:
    assert "Password: not set" in login("list", ACTL_AGENT="fake-000000000001")


def test_the_whole_life_of_a_password_on_a_public_server() -> None:
    secret, recovery = add_with_totp()
    configure(PUBLIC)

    listed = login("list")
    assert "Exposure: public (https://agents.example.com via 127.0.0.1:8790)" in listed
    assert "Password: on, authenticator code on, 10 recovery codes left" in listed
    assert secret not in listed

    fresh = answer("recovery")["recovery"]
    assert len(fresh) == 10 and set(fresh).isdisjoint(recovery)

    for what in ("password", "totp"):
        said = login("remove", what, expect=3)
        assert "last sign-in method that the internet accepts" in said
        assert "actl web login add" in said
    state = answer("list")["password"]
    assert state["set"] and state["totp"]

    configure("")
    assert answer("remove", "totp")["removed"] is True
    assert answer("remove", "password")["removed"] is True
    assert "Password: not set" in login("list")

    journal = Paths.from_env().auth_dir / "audit.jsonl"
    text = journal.read_text()
    assert not any(s in text for s in (GOOD, secret, *recovery, *fresh))


def test_a_running_public_server_keeps_its_last_method() -> None:
    add_with_totp()
    configure(PUBLIC)
    with ServerProcess():
        configure("")  # edited since the start: the server is still public
        assert "the internet accepts" in login("remove", "password", expect=3)
    assert answer("remove", "password")["removed"] is True


def test_a_code_from_the_command_line_proves_it_is_you_once() -> None:
    with ServerProcess("--pair") as server:
        url = server.url.replace("127.0.0.1", "localhost")
        browser: HttpSession = pair(url, server.pair_link)
        device = browser.get("/api/session").json()["device"]["id"]
        StepUp(Paths.from_env()).forget(device)  # the proof of the pairing lapses at once
        refused = browser.post("/api/pair", {"via": "click"})
        assert refused.status == 403 and refused.json()["code"] == "step_up"
        assert "code" in refused.json()["methods"]

        code = answer("code")["code"]
        proven = browser.post("/api/login/step-up", {"method": "code", "code": code})
        assert proven.status == 200, proven.body
        assert browser.post("/api/pair", {"via": "click"}).status == 200

        StepUp(Paths.from_env()).forget(device)
        again = browser.post("/api/login/step-up", {"method": "code", "code": code})
        assert again.status == 403
    assert code not in (Paths.from_env().auth_dir / "audit.jsonl").read_text()


def test_a_password_set_here_signs_in_with_the_code() -> None:
    secret, recovery = add_with_totp()
    with ServerProcess() as server:
        url = server.url.replace("127.0.0.1", "localhost")
        assert HttpSession(url).post("/login/password/verify", {"password": GOOD}).status == 403
        signed = HttpSession(url).post(
            "/login/password/verify", {"password": GOOD, "recovery": recovery[0]}
        )
        assert signed.status == 200, signed.body
        login("add", "password", "--password-stdin", "--yes", stdin=OTHER + "\n")
        code = totp.at(secret, int(SystemClock().now() // totp.PERIOD) + 1)
        found = HttpSession(url).post("/login/password/verify", {"password": OTHER, "otp": code})
        assert found.status == 200, found.body
