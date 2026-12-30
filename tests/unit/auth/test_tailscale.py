import json
import time
from pathlib import Path

import pytest

from agentctl_core.auth.exposure import TAILNET_V4, TAILNET_V6
from agentctl_core.auth.tailscale import Tailscale, TailscaleError, TailscaleProvider
from agentctl_core.auth.types import LoginContext
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import Denied, Refused

FAKE = Path(__file__).parents[2] / "integration" / "exposure" / "fake_tailscale.py"
PEER = str(TAILNET_V4[7])
PEER_V6 = str(TAILNET_V6[7])


def _user(**node: object) -> dict:
    return {
        "Node": {"StableID": "nAbC123CNTRL", "ComputedName": "phone", **node},
        "UserProfile": {"ID": 1234567, "LoginName": "alice@example.com"},
    }


@pytest.fixture
def answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "answers.json"
    monkeypatch.setenv("FAKE_TAILSCALE_ANSWERS", str(path))

    def write(**data: object) -> Path:
        path.write_text(json.dumps({"status": {"Self": {"ID": "nOWN"}}, **data}))
        return path

    write(whois={PEER: _user()})
    write.path = path  # type: ignore[attr-defined]
    return write


def _calls(answers) -> list[list[str]]:
    path = Path(f"{answers.path}.calls")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _client(timeout: float = 10.0, binary: str = str(FAKE)) -> Tailscale:
    return Tailscale(Config({"web": {"tailscale": {"bin": binary, "timeout_s": timeout}}}))


def _context(**fields: object) -> LoginContext:
    values = {
        "public_origin": "https://box1.example.com",
        "secure": True,
        "rp_id": "box1.example.com",
        "listener": "ts",
        "trust": "tailscale",
        "client": PEER,
        "headers": {"tailscale-user-login": "alice@example.com"},
    }
    return LoginContext(**{**values, **fields})


def _verify(ctx: LoginContext, purpose: str = "login"):
    return TailscaleProvider(_client).verify(ctx, {"purpose": purpose})


def _denied(ctx: LoginContext, purpose: str = "login") -> str:
    with pytest.raises(Denied) as refused:
        _verify(ctx, purpose)
    return refused.value.code


# -- the client --------------------------------------------------------------------------------


def test_whois_and_status_run_the_command_without_a_shell(answers) -> None:
    answers(status={"Self": {}}, whois={PEER: _user()})
    assert _client().status() == {"Self": {}}
    assert _client().whois(PEER)["Node"]["ComputedName"] == "phone"
    assert _calls(answers) == [["status", "--json"], ["whois", "--json", PEER]]


@pytest.mark.parametrize(
    "target",
    ["--help", "-h", "1", "a" * 48, f"{PEER} x", f"{PEER}\n", f"{PEER};id", "example.com", ""],
)
def test_a_target_that_is_not_an_address_is_never_run(answers, target: str) -> None:
    with pytest.raises(TailscaleError) as refused:
        _client().whois(target)
    assert refused.value.code == "bad_target"
    assert _calls(answers) == []


@pytest.mark.parametrize(
    ("behaviour", "code"),
    [("flood", "too_large"), ("garbage", "bad_output"), ("list", "bad_output"), ("fail", "failed")],
)
def test_a_client_that_misbehaves(answers, behaviour: str, code: str) -> None:
    answers(behaviour=behaviour)
    with pytest.raises(TailscaleError) as failed:
        _client().whois(PEER)
    assert failed.value.code == code


def test_a_hanging_client_is_killed_after_the_timeout(answers) -> None:
    answers(behaviour="hang")
    started = time.monotonic()
    with pytest.raises(TailscaleError) as failed:
        _client(timeout=0.5).whois(PEER)
    assert failed.value.code == "timeout"
    assert time.monotonic() - started < 5


def test_an_unknown_peer_and_a_missing_program(answers) -> None:
    with pytest.raises(TailscaleError) as failed:
        _client().whois(str(TAILNET_V4[9]))
    assert failed.value.code == "not_found"
    with pytest.raises(TailscaleError) as failed:
        _client(binary="/nonexistent/tailscale").status()
    assert failed.value.code == "unavailable"


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_a_silly_timeout_falls_back_to_the_default(timeout: float) -> None:
    assert _client(timeout=timeout)._timeout_s == 3.0


# -- the provider ------------------------------------------------------------------------------


def test_only_requests_through_tailscale_are_offered() -> None:
    provider = TailscaleProvider(_client)
    assert provider.available(_context()).ok
    refused = provider.available(_context(trust="none"))
    assert not refused.ok and "Tailscale" in refused.reason
    assert provider.begin(_context(), {"purpose": "login"}) == {}


def test_behind_serve_the_identity_is_what_whois_says(answers) -> None:
    identity = _verify(_context())
    assert (identity.provider, identity.subject, identity.amr) == (
        "tailscale",
        "1234567",
        ("tailscale",),
    )
    assert identity.device_hint == "nAbC123CNTRL"
    assert identity.label == "alice@example.com on phone"
    assert _calls(answers) == [["whois", "--json", PEER], ["status", "--json"]]


@pytest.mark.parametrize(
    ("client", "port", "target"),
    [(PEER, 40000, f"{PEER}:40000"), (PEER_V6, 40000, f"[{PEER_V6}]:40000")],
)
def test_directly_the_peer_and_port_are_asked_and_no_header_read(
    answers, client: str, port: int, target: str
) -> None:
    answers(whois={target: _user(ComputedName="", Hostinfo={"Hostname": "box2"})})
    forged = {"tailscale-user-login": "mallory@example.com"}
    identity = _verify(_context(client=client, client_port=port, headers=forged))
    assert identity.label == "alice@example.com on box2"
    assert _calls(answers) == [["whois", "--json", target], ["status", "--json"]]


def test_an_encoded_login_is_decoded(answers) -> None:
    answers(whois={PEER: {**_user(), "UserProfile": {"ID": 5, "LoginName": "bö@example.com"}}})
    header = {"tailscale-user-login": "=?utf-8?q?b=C3=B6=40example=2Ecom?="}
    assert _verify(_context(headers=header)).subject == "5"


def test_a_long_label_is_cut(answers) -> None:
    answers(whois={PEER: _user(ComputedName="p" * 200)})
    assert len(_verify(_context()).label) == 80


@pytest.mark.parametrize("purpose", ["step_up", "enrol", ""])
def test_an_ambient_sign_in_is_never_a_proof(answers, purpose: str) -> None:
    assert _denied(_context(), purpose) == "ambient"
    assert _calls(answers) == []


def test_without_trust_or_header_nothing_is_asked(answers) -> None:
    assert _denied(_context(trust="none")) == "unavailable"
    assert _denied(_context(headers={})) == "header"
    assert _denied(_context(headers={"tailscale-user-login": "=?nope?q?x?="})) == "header"
    assert _calls(answers) == []


@pytest.mark.parametrize(
    ("found", "code"),
    [
        (_user(Tags=["tag:server"]), "tagged"),
        ({**_user(), "UserProfile": {"LoginName": "alice@example.com"}}, "no_user"),
        ({**_user(), "UserProfile": {"ID": 0, "LoginName": "alice@example.com"}}, "no_user"),
        ({**_user(), "UserProfile": {"ID": True, "LoginName": "alice@example.com"}}, "no_user"),
        ({**_user(), "UserProfile": {"ID": 7, "LoginName": "bob@example.com"}}, "mismatch"),
        ({**_user(), "UserProfile": {"ID": 7}}, "mismatch"),
        (_user(StableID=""), "no_node"),
        (_user(StableID=17), "no_node"),
        ({"UserProfile": {"ID": 7, "LoginName": "alice@example.com"}}, "no_node"),
        ({"Node": 1, "UserProfile": []}, "no_user"),
    ],
)
def test_refused_answers(answers, found: dict, code: str) -> None:
    answers(whois={PEER: found})
    assert _denied(_context()) == code


def test_a_failing_client_is_a_refusal(answers) -> None:
    assert _denied(_context(client=str(TAILNET_V4[9]))) == "whois"
    assert _denied(_context(client="2001:db8::1%eth0", client_port=4)) == "whois"


def test_listing_takes_a_number_only() -> None:
    provider = TailscaleProvider(_client)
    subject = provider.enrol(_context(), {"subject": "1234567", "label": "alice\nphone"})
    assert (subject.provider, subject.subject, subject.label) == (
        "tailscale",
        "1234567",
        "alice phone",
    )
    for wrong in ({}, {"subject": "alice@example.com"}, {"subject": 5}, {"subject": "٣"}):
        with pytest.raises(Refused):
            provider.enrol(_context(), wrong)
    provider.forget(subject)


def test_me_is_this_machines_user(answers) -> None:
    answers(status={"Self": {"UserID": 42}, "User": {"42": {"LoginName": "alice@example.com"}}})
    me = TailscaleProvider(_client).me()
    assert (me.subject, me.label) == ("42", "alice@example.com")


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ({"Self": {"UserID": 42, "Tags": ["tag:server"]}}, "tagged"),
        ({"Self": {"UserID": 42}, "User": {}}, "bad_output"),
        ({}, "bad_output"),
    ],
)
def test_a_machine_without_a_user_has_no_me(answers, status: dict, code: str) -> None:
    answers(status=status)
    with pytest.raises(TailscaleError) as failed:
        TailscaleProvider(_client).me()
    assert failed.value.code == code


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ({"Self": {"ID": "nAbC123CNTRL"}}, "this_machine"),
        ({"Self": {"ID": "nOWN", "TailscaleIPs": [PEER]}}, "this_machine"),
        ({"Self": {}}, "status"),
        ({}, "status"),
    ],
)
def test_the_machine_itself_is_no_proof_of_a_person(answers, status: dict, code: str) -> None:
    answers(whois={PEER: _user()}, status=status)
    assert _denied(_context()) == code
