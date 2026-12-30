"""`actl web serve` as a real process refuses what would expose it, before it binds anything."""

from __future__ import annotations

import json
import signal
import socket

import pytest

from agentctl_core.testing.web import free_port

pytestmark = pytest.mark.integration

URL = "https://agents.example.com"


def listening(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def refused(person, *argv: str) -> str:
    done = person.run("web", "serve", "--json", *argv)
    assert done.returncode == 2, (done.returncode, done.stdout, done.stderr)
    assert done.stdout == ""
    return done.stderr


def test_the_wildcard_with_nothing(configure, person) -> None:
    port = free_port()
    paths = configure(f'[[web.listen]]\naddress = "0.0.0.0:{port}"\n')
    said = refused(person)
    assert "actl: refusing to start: this server would be reachable from the internet" in said
    assert "actl web login add password --totp" in said and "actl doctor --exposure" in said
    assert not listening(port) and not (paths.state_dir / "web.json").exists()


@pytest.mark.parametrize(
    ("config", "code_words"),
    [
        (f'[web]\npublic_url = "{URL}"\n', "No sign-in method fits the internet"),
        ('[[web.listen]]\naddress = "192.0.2.10:8790"\n', "plain HTTP on the local network"),
        (
            f'[web]\ninsecure_lan = true\npublic_url = "{URL}"\n'
            '[[web.listen]]\naddress = "192.0.2.10:8790"\n',
            "insecure_lan is only for a local network",
        ),
        ('[web]\npublic_url = "http://agents.example.com"\n', "must be https"),
        ('[[web.listen]]\naddress = "box1:8790"\n', "a name cannot be listened on"),
    ],
)
def test_other_refusals(configure, person, config: str, code_words: str) -> None:
    paths = configure(config)
    assert code_words in refused(person)
    assert not (paths.state_dir / "web.json").exists()


def test_a_password_with_a_code_lets_a_public_server_start(configure, person, needs) -> None:
    from agentctl_core.auth.login import LoginService
    from agentctl_core.auth.password import PasswordProvider
    from agentctl_core.web import logincmd

    needs(logincmd.run, LoginService.enrolled, PasswordProvider.set_password)
    configure(f'[web]\npublic_url = "{URL}"\n')
    assert "No sign-in method" in refused(person, "--port", "0")
    person.add_password("violet kettle harbour 7")
    server = person.start("web", "serve", "--json", "--port", "0")
    line = json.loads(server.stdout.readline())
    assert line["url"].startswith("http://127.0.0.1:") and "setup" not in line
    server.send_signal(signal.SIGTERM)
    assert server.wait(20) == 0


def test_a_local_server_needs_nothing(configure, person) -> None:
    paths = configure("")
    server = person.start("web", "serve", "--json", "--port", "0")
    assert json.loads(server.stdout.readline())["pair"]
    found = json.loads((paths.state_dir / "web.json").read_text())
    assert (found["exposure"], found["public_url"], found["bad_hosts"]) == ("local", "", [])
    server.send_signal(signal.SIGTERM)
    assert server.wait(20) == 0
