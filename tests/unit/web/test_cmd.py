import argparse
import io
import json

import pytest

from agentctl_core.auth import pairing as pairing_module
from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.types import Identity
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor
from agentctl_core.web import cmd


@pytest.fixture(autouse=True)
def person(monkeypatch):
    """The tests may themselves run inside an agent."""
    monkeypatch.setattr(cmd.rails, "cli_actor", lambda: Actor("cli", human=True))


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _run(*argv: str, out: io.StringIO | None = None) -> tuple[int, str]:
    parser = argparse.ArgumentParser(prog="actl web")
    cmd.command.configure(parser)
    out = out or io.StringIO()
    return cmd.command.run(parser.parse_args(argv), out), out.getvalue()


def _json(*argv: str) -> dict:
    code, text = _run(*argv, "--json")
    assert code == 0
    return json.loads(text)


def _device(name: str = "phone") -> str:
    store = SessionStore(Paths.from_env())
    return store.issue(Identity("pair", "pair:x"), name=name, role="owner", method="pair")[1].id


def test_serve_options() -> None:
    parser = argparse.ArgumentParser()
    cmd.command.configure(parser)
    args = parser.parse_args(["serve"])
    assert (args.port, args.fixture, args.clock, args.speed, args.qr) == (
        None,
        False,
        "real",
        1.0,
        None,
    )
    args = parser.parse_args(
        ["serve", "--fixture", "--seed", "3", "--clock", "manual", "--no-qr", "--port", "0"]
    )
    assert (args.seed, args.clock, args.qr, args.port) == (3, "manual", False, 0)


def test_pair_gives_a_code_that_works() -> None:
    found = _json("pair", "--name", "tablet", "--viewer")
    assert found["role"] == "viewer"
    assert found["link"] == f"http://127.0.0.1:8790/login#pair={found['code']}"
    grant = Pairing(Paths.from_env()).redeem(found["code"])
    assert (grant.name, grant.role) == ("tablet", "viewer")


def test_a_qr_code_is_shown_on_a_terminal_or_on_request() -> None:
    assert "█" not in _run("pair")[1]
    assert "█" in _run("pair", "--qr")[1]
    assert "█" in _run("pair", out=Terminal())[1]
    assert "█" not in _run("pair", "--no-qr", out=Terminal())[1]


def test_pair_uses_the_running_server_and_the_public_address() -> None:
    paths = Paths.from_env()
    paths.ensure()
    (paths.state_dir / "web.json").write_text('{"urls": ["http://127.0.0.1:9999/"]}')
    assert _json("pair")["link"].startswith("http://127.0.0.1:9999/login#")
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text('[web]\npublic_url = "https://agents.example.com"\n')
    assert _json("pair")["link"].startswith("https://agents.example.com/login#")


def test_pair_after_a_lock(monkeypatch) -> None:
    monkeypatch.setattr(pairing_module, "MAX_FAILS", 5)
    pairing = Pairing(Paths.from_env())
    pairing.create()  # a guess counts only while a code is waiting
    for _ in range(5):
        pairing.redeem("AAAAAAAA")
    with pytest.raises(Refused):
        _run("pair")
    code, text = _run("pair", "--unlock")
    assert code == 0 and "Link: http://" in text


def test_devices_and_revoke() -> None:
    assert _json("devices") == {"devices": []}
    first, second = _device("phone"), _device("laptop")
    assert {d["id"] for d in _json("devices")["devices"]} == {first, second}
    assert "laptop" in _run("devices")[1]
    assert [d["id"] for d in _json("revoke", first)["revoked"]] == [first]
    assert [d["id"] for d in _json("revoke", "--all")["revoked"]] == [second]
    assert "No paired devices." in _run("revoke", "--all")[1]
    names = [e.name for _, e in Journal(Paths.from_env().journal_dir).read(_today())]
    assert names.count("device.revoked") == 2  # a running server hears of it through the journal


def _today() -> str:
    return Journal(Paths.from_env().journal_dir).days()[-1]


def test_an_unknown_device() -> None:
    with pytest.raises(NotFound):
        _run("revoke", "deadbeef")


@pytest.mark.parametrize(
    "argv", [("pair",), ("revoke", "--all"), ("serve", "--setup"), ("serve", "--pair")]
)
def test_an_agent_cannot_pair_or_revoke(monkeypatch, argv) -> None:
    monkeypatch.setattr(cmd.rails, "cli_actor", lambda: Actor("cli", agent="unknown"))
    with pytest.raises(Refused) as caught:
        _run(*argv)
    assert caught.value.code == "inside_agent"
    assert _run("devices")[0] == 0


def test_setup_is_an_option_of_serve() -> None:
    parser = argparse.ArgumentParser()
    cmd.command.configure(parser)
    assert parser.parse_args(["serve", "--setup"]).setup is True
    assert parser.parse_args(["serve"]).setup is False


def test_login_goes_to_the_login_command_even_inside_an_agent(monkeypatch) -> None:
    monkeypatch.setattr(cmd.rails, "cli_actor", lambda: Actor("cli", agent="unknown"))
    monkeypatch.setattr(cmd.logincmd, "run", lambda args, out: 7)
    args = argparse.Namespace(web_command="login")
    assert cmd.command.run(args, io.StringIO()) == 7  # it refuses the changes itself


@pytest.mark.parametrize(
    ("config", "link"),
    [
        ('address = "0.0.0.0:81"', "http://127.0.0.1:81/"),
        ('address = "[::]:81"', "http://[::1]:81/"),
        ('address = "192.0.2.10:81"\ntls_cert = "/c"\ntls_key = "/k"', "https://192.0.2.10:81/"),
    ],
)
def test_the_address_for_a_browser_comes_from_the_listeners(config: str, link: str) -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text(f"[[web.listen]]\n{config}\n")
    assert _json("pair")["link"].startswith(f"{link}login#pair=")


def test_no_address_for_a_browser() -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text('[[web.listen]]\naddress = "unix:/s"\n')
    with pytest.raises(Refused):
        _run("pair")


def test_revoking_a_device_of_a_machine_says_it_is_blocked() -> None:
    store = SessionStore(Paths.from_env())
    identity = Identity("tailscale", "alice@example.com", device_hint="n1")
    device = store.issue(identity, name="box1", role="owner", method="tailscale")[1]
    status, text = _run("revoke", device.id)
    assert status == 0 and "actl web login unblock tailscale n1" in text
    assert "unblock" not in _run("revoke", _device())[1]


@pytest.mark.parametrize(
    ("agent", "fixture", "records", "allowed"),
    [
        (None, False, True, True),
        ("unknown", False, False, False),
        ("unknown", True, True, False),
        ("unknown", True, False, True),
    ],
)
def test_who_is_shown_a_pairing_code(monkeypatch, agent, fixture, records, allowed) -> None:
    monkeypatch.setattr(cmd.rails, "cli_actor", lambda: Actor("cli", human=not agent, agent=agent))
    paths = Paths.from_env()
    paths.ensure()
    if records:
        (paths.records_dir / "claude-1.json").write_text("{}")
    assert cmd.may_pair(argparse.Namespace(fixture=fixture)) is allowed


def test_revoking_ends_the_other_sessions_of_the_machine_too() -> None:
    store = SessionStore(Paths.from_env())
    identity = Identity("tailscale", "alice@example.com", device_hint="n1")
    ids = [store.issue(identity, name="box1", role="owner", method="tailscale")[1].id for _ in "ab"]
    status, text = _run("revoke", ids[1])
    assert status == 0 and all(f"signed out {i}" in text for i in ids)
    assert text.count("unblock tailscale n1") == 1
    assert store.devices() == []


def test_revoking_says_what_still_works() -> None:
    issue = SessionStore(Paths.from_env()).issue
    device = issue(Identity("passkey", "k"), name="phone", role="owner", method="passkey")[1]
    assert "still works" in _run("revoke", device.id)[1]


def test_a_session_that_had_ended_is_not_called_blocked() -> None:
    store = SessionStore(Paths.from_env())
    identity = Identity("tailscale", "alice@example.com", device_hint="n1")
    device = store.issue(identity, name="box1", role="owner", method="tailscale")[1]
    store.revoke(device.id, reason="logout")
    text = _run("revoke", device.id)[1]
    assert "was already signed out" in text and "blocked" not in text
