"""The exposure rules: reading a listener, address classes, the plan and every refusal."""

from __future__ import annotations

import os
from ipaddress import IPv4Network, IPv6Address, IPv6Network
from pathlib import Path

import pytest

from agentctl_core.auth import exposure, runtime
from agentctl_core.auth.exposure import TAILNET_V4, TAILNET_V6, Enrolled
from agentctl_core.kernel.config import Config

UID = 1000
TS = str(TAILNET_V4[7])
TS_OTHER = str(TAILNET_V4[8])
TS6 = str(TAILNET_V6[7])
TEN = str(IPv4Network((0x0A000000, 8))[5])
ULA = str(IPv6Network((0xFC << 120, 7))[5])
LINK6 = str(IPv6Address((0xFE80 << 112) + 1))
TS_DOMAIN = "." + exposure.TAILNET_SUFFIX
TAILNET = "example-tailnet" + TS_DOMAIN
NAME = f"box1.{TAILNET}"
URL = "https://agents.example.com"
TLS = {"tls_cert": "/c.pem", "tls_key": "/k.pem"}


def plan(*listen: dict, port: int | None = None, ips=(), suffix="", **web) -> exposure.Plan:
    settings = Config({"web": {"listen": list(listen) or [{"address": "127.0.0.1:8790"}], **web}})
    return exposure.classify(settings, port=port, tailnet_ips=ips, magic_suffix=suffix, own_uid=UID)


SOMETHING = Enrolled(sso=1)


def codes(found: exposure.Plan, enrolled: Enrolled = SOMETHING) -> list[str]:
    return [problem.code for problem in exposure.check(found, enrolled)]


def raised(*listen: dict, **web) -> str:
    with pytest.raises(exposure.ExposureError) as caught:
        plan(*listen, **web)
    return caught.value.problems[0].code


# -- reading a listener ----------------------------------------------------------------------------


def test_a_listener_is_read() -> None:
    entry = {
        "address": "[::1]:9",
        "trust": "proxy",
        "peers": [0, 5],
        "group": "web",
        "proxy_secret_file": "/s",
        "proxy_peers": ["127.0.0.1", "192.0.2.0/24"],
        "proxy_hops": 2,
        "identity_headers": ["X-Remote-User"],
        **TLS,
    }
    found = exposure.parse_listen(entry, own_uid=UID)
    assert (found.kind, found.host, found.port, found.trust) == ("tcp", "::1", 9, "proxy")
    assert found.peers == (0, 5) and found.proxy_hops == 2
    assert found.identity_headers == ("x-remote-user",)
    assert found.proxy_peers == ("127.0.0.1", "192.0.2.0/24")
    unix = exposure.parse_listen({"address": "unix:/run/a.sock"}, own_uid=UID)
    assert (unix.kind, unix.path, unix.trust, unix.peers) == ("unix", "/run/a.sock", "none", (0,))


@pytest.mark.parametrize(
    ("address", "host"),
    [
        ("LOCALHOST:1", "localhost"),
        ("127.0.0.1:65535", "127.0.0.1"),
        (f"[{LINK6}%eth0]:80", f"{LINK6}%eth0"),
        ("[::]:80", "::"),
    ],
)
def test_addresses(address: str, host: str) -> None:
    assert exposure.parse_listen({"address": address}, own_uid=UID).host == host


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.0.0.1:0",
        "127.0.0.1:65536",
        "127.0.0.1:-1",
        "127.0.0.1: 80",
        "::1:80",
        "unix:relative",
        "unix:",
        "unix:/" + "a" * 120,
        "unix:/a\0b",
    ],
)
def test_bad_addresses(address: str) -> None:
    assert raised({"address": address}) == "bad_entry"


@pytest.mark.parametrize(
    "address",
    [
        "box1:80",
        "example.com:80",
        "localhost.:80",
        "[localhost]:80",
        "[127.0.0.1]:80",
        "127.1:80",
        ":80",
        "localhost%lo:80",
        "127.0.0.1%lo:80",
    ],
)
def test_names_are_refused(address: str) -> None:
    assert raised({"address": address}) == "hostname"


@pytest.mark.parametrize(
    "extra",
    [
        {"tls_certt": "/c"},
        {"tls_cert": 1},
        {"peers": [True]},
        {"peers": "0"},
        {"proxy_hops": 0},
        {"proxy_hops": True},
        {"proxy_hops": "1"},
        {"proxy_peers": ["box1"]},
        {"proxy_peers": [1]},
        {"identity_headers": ["x_user"]},
        {"identity_headers": ["a b"]},
        {"identity_headers": [""]},
        {"group": None},
    ],
)
def test_wrong_keys_and_values(extra: dict) -> None:
    assert raised({"address": "127.0.0.1:80", **extra}) == "bad_entry"


def test_trust_uid_and_tls_pairs() -> None:
    assert raised({"address": "127.0.0.1:80", "trust": "cloud"}) == "trust_unknown"
    assert raised({"address": "unix:/a", "trust": "tailscale", "peers": [UID]}) == "own_uid"
    assert raised({"address": "unix:/a", "peers": [0, UID]}) == "own_uid"
    assert raised({"address": "127.0.0.1:80", "tls_cert": "/c"}) == "tls_pair"
    assert raised({"address": "127.0.0.1:80", "tls_key": "/k"}) == "tls_pair"
    # root's default peers are its own id: refused only where the peers matter
    exposure.parse_listen({"address": "unix:/a"}, own_uid=0)
    with pytest.raises(exposure.ExposureError):
        exposure.parse_listen({"address": "unix:/a", "trust": "tailscale"}, own_uid=0)


def test_no_listener_and_bad_ports() -> None:
    for settings in ({"listen": []}, {"port": "80"}, {"port": True}, {"port": 70000}):
        with pytest.raises(exposure.ExposureError):
            exposure.classify(Config({"web": settings}), own_uid=UID)


# -- classes ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("localhost", "local"),
        ("127.0.0.1", "local"),
        ("127.200.0.9", "local"),
        ("::1", "local"),
        ("::ffff:127.0.0.1", "local"),
        ("0.0.0.0", "public"),
        ("::", "public"),
        ("::ffff:0.0.0.0", "public"),
        (TS, "tailnet"),
        (TS6, "tailnet"),
        (f"::ffff:{TS}", "tailnet"),
        (TS_OTHER, "public"),
        (TEN, "lan"),
        (str(IPv4Network((0xAC100000, 12))[1]), "lan"),
        (str(IPv4Network((0xC0A80000, 16))[1]), "lan"),
        (str(IPv4Network((0xA9FE0000, 16))[1]), "lan"),
        (ULA, "lan"),
        (LINK6, "lan"),
        (f"{LINK6}%eth0", "lan"),
        ("192.0.2.10", "lan"),
        ("::ffff:192.0.2.10", "lan"),
        ("198.51.100.1", "public"),
        ("203.0.113.1", "public"),
        ("2001:db8::1", "public"),
    ],
)
def test_address_classes(host: str, expected: str) -> None:
    assert exposure.address_class(host, (TS, TS6)) == expected


def test_a_name_has_no_address_class() -> None:
    with pytest.raises(ValueError):
        exposure.address_class("box1", ())


@pytest.mark.parametrize(
    ("url", "suffix", "expected"),
    [
        ("", "", "local"),
        ("http://localhost:8790", "", "local"),
        ("https://LocalHost./", "", "local"),
        ("https://127.0.0.1", "", "local"),
        ("https://[::1]:1", "", "local"),
        (f"https://{NAME}", "", "tailnet"),
        (f"https://{NAME.upper()}.", "", "tailnet"),
        (f"https://{NAME}", TAILNET, "tailnet"),
        (f"https://{NAME}", "other" + TS_DOMAIN, "public"),
        (f"https://{TS}", "", "tailnet"),
        (f"https://{TS_OTHER}", "", "public"),
        ("http://192.0.2.10:8790", "", "lan"),
        ("https://box1", "", "public"),
        ("https://box1.localhost", "", "public"),
        (URL, "", "public"),
    ],
)
def test_url_classes(url: str, suffix: str, expected: str) -> None:
    assert exposure.url_class(url, (TS,), suffix) == expected


@pytest.mark.parametrize(
    "url",
    [
        "agents.example.com",
        "ftp://example.com",
        "https://example.com/app",
        "https://example.com?x",
        "https://example.com#x",
        "https://user@example.com",
        "https://example.com:0",
        "https://example.com:99999",
        "https://",
        "https://[box1]",
        "https://exa mple.com",
    ],
)
def test_a_url_that_is_not_one(url: str) -> None:
    assert raised(public_url=url) == "url_scheme"


# -- the plan --------------------------------------------------------------------------------------


def test_the_default_is_local() -> None:
    found = plan()
    assert (found.cls, found.url_class, found.public_url) == ("local", "local", "")
    assert exposure.check(found, Enrolled()) == []


def test_the_class_is_the_most_exposed_one() -> None:
    found = plan({"address": "127.0.0.1:1"}, {"address": "192.0.2.10:2", **TLS})
    assert [spec.cls for spec in found.listeners] == ["local", "lan"] and found.cls == "lan"
    assert plan(public_url=URL).cls == "public"
    assert plan(public_url="https://127.0.0.1").cls == "local"


def test_listener_classes_by_trust() -> None:
    proxy = plan({"address": "unix:/a", "trust": "proxy"}, public_url=URL)
    assert proxy.listeners[0].cls == "public"
    plain = plan({"address": "unix:/a"}, public_url=URL)
    assert plain.listeners[0].cls == "local" and plain.cls == "public"
    tail = plan({"address": "unix:/a", "trust": "tailscale"}, public_url=f"https://{NAME}")
    assert (tail.listeners[0].cls, tail.cls) == ("tailnet", "tailnet")


def test_port_replaces_the_first_tcp_port_and_keeps_the_class() -> None:
    found = plan(
        {"address": "unix:/a"},
        {"address": "192.0.2.10:1", **TLS},
        {"address": "127.0.0.1:2"},
        port=9,
    )
    assert [spec.port for spec in found.listeners] == [0, 9, 2] and found.cls == "lan"
    assert plan(port=0).listeners[0].port == 0
    assert plan(port=None).listeners[0].port == 8790


# -- the check -------------------------------------------------------------------------------------


def test_plain_http_beyond_this_computer() -> None:
    assert codes(plan({"address": "0.0.0.0:1"})) == ["plain_public"]
    assert codes(plan({"address": "192.0.2.10:1"})) == ["plain_lan"]
    assert codes(plan({"address": "192.0.2.10:1"}, insecure_lan=True)) == []
    assert codes(plan({"address": "192.0.2.10:1", **TLS})) == []
    assert codes(plan({"address": f"{TS}:1"}, ips=(TS,)), Enrolled(identities=1)) == [
        "plain_tailnet"
    ]
    # insecure_lan does not excuse the tailnet
    found = plan({"address": f"{TS}:1"}, ips=(TS,), insecure_lan=True)
    assert "plain_tailnet" in codes(found, Enrolled(identities=1))


def test_insecure_lan_is_only_for_a_local_network() -> None:
    assert "insecure_scope" in codes(plan({"address": "0.0.0.0:1", **TLS}, insecure_lan=True))
    found = plan({"address": "192.0.2.10:1"}, insecure_lan=True, public_url=URL)
    assert "insecure_scope" in codes(found)


def test_an_http_url() -> None:
    assert "url_scheme" in codes(plan(public_url="http://agents.example.com"))
    assert "url_scheme" in codes(plan(public_url=f"http://{NAME}"), Enrolled(identities=1))
    lan = plan(
        {"address": "192.0.2.10:8790"},
        public_url="http://192.0.2.10:8790",
        insecure_lan=True,
    )
    assert lan.cls == "lan" and codes(lan) == []
    assert "url_scheme" in codes(plan(public_url="http://192.0.2.10:8790"))
    assert codes(plan(public_url="http://localhost:8790")) == []


def test_tailscale_listeners() -> None:
    https = f"https://{NAME}"
    serve = {"address": "unix:/a", "trust": "tailscale"}
    ids = Enrolled(identities=1)
    assert codes(plan(serve, public_url=https), ids) == []
    for url in ("", URL, "https://127.0.0.1"):
        assert "tailscale_https" in codes(plan(serve, public_url=url), ids)
    direct = {"address": f"{TS}:1", "trust": "tailscale"}
    assert codes(plan({**direct, **TLS}, ips=(TS,)), ids) == []
    assert set(codes(plan(direct, ips=(TS,)), ids)) == {"tailscale_https", "plain_tailnet"}
    for address in (f"{TS_OTHER}:1", "127.0.0.1:1", "0.0.0.0:1", "192.0.2.10:1"):
        found = plan({"address": address, "trust": "tailscale", **TLS}, ips=(TS,))
        assert codes(found, ids) == ["tailscale_address"]


def test_proxy_listeners() -> None:
    unix = {"address": "unix:/a", "trust": "proxy"}
    assert codes(plan(unix, public_url=URL)) == []
    assert codes(plan(unix)) == ["proxy_url"]
    tcp = {"address": "127.0.0.1:1", "trust": "proxy", **TLS}
    proof = {"proxy_secret_file": "/s", "proxy_peers": ["127.0.0.1"]}
    assert codes(plan({**tcp, **proof}, public_url=URL)) == []
    for part in ({}, {"proxy_secret_file": "/s"}, {"proxy_peers": ["127.0.0.1"]}):
        assert codes(plan({**tcp, **part}, public_url=URL)) == ["proxy_proof"]
    # plain HTTP is judged by the address: loopback behind a TLS proxy is fine, anything else not
    bare = {"address": "127.0.0.1:1", "trust": "proxy", **proof}
    assert plan(bare, public_url=URL).cls == "public"
    assert codes(plan(bare, public_url=URL)) == []
    lan = {**bare, "address": "192.0.2.10:1", "proxy_peers": ["192.0.2.1"]}
    assert codes(plan(lan, public_url=URL)) == ["plain_lan"]
    assert codes(plan(lan, public_url=URL, insecure_lan=True)) == ["insecure_scope"]


def test_unknown_addresses_when_tailscale_does_not_answer() -> None:
    found = plan({"address": f"{TS}:1", **TLS})
    assert found.cls == "public"
    text = exposure.refusal(found, exposure.check(found, Enrolled()))
    assert "`tailscale status` gave no address" in text
    known = plan({"address": f"{TS}:1", **TLS}, ips=(TS,))
    assert "tailscale status" not in exposure.refusal(known, exposure.check(known, Enrolled()))


@pytest.mark.parametrize(
    ("rp_ids", "starts"),
    [
        (("agents.example.com",), True),
        (("AGENTS.EXAMPLE.COM",), True),
        (("localhost",), False),
        (("example.com",), False),
        (("other.example.com", "localhost"), False),
    ],
)
def test_only_a_passkey_for_the_public_host_counts(rp_ids, starts: bool) -> None:
    found = plan(public_url=f"{URL}:8443/")
    assert (codes(found, Enrolled(passkey_rp_ids=rp_ids)) == []) is starts


def test_an_ip_address_is_never_a_passkey_host() -> None:
    found = plan({"address": "192.0.2.10:1", **TLS}, public_url="https://192.0.2.10:1")
    assert codes(found, Enrolled(passkey_rp_ids=("192.0.2.10",))) == ["no_method"]


@pytest.mark.parametrize(
    ("listen", "web", "command"),
    [
        ({"address": "0.0.0.0:1", **TLS}, {}, "actl web login add password --totp"),
        ({"address": "0.0.0.0:1", **TLS}, {"public_url": URL}, f"prints at {URL}"),
        ({"address": f"{TS}:1", **TLS}, {"ips": (TS,)}, "actl web login add tailscale --me"),
        ({"address": "192.0.2.10:1", **TLS}, {}, "actl web pair"),
    ],
)
def test_the_fix_names_the_command(listen: dict, web: dict, command: str) -> None:
    ips = web.pop("ips", ())
    (problem,) = exposure.check(plan(listen, ips=ips, **web), Enrolled())
    assert problem.code == "no_method" and command in problem.fix


def test_setup_is_possible_only_for_a_missing_method_on_private_listeners() -> None:
    def possible(found: exposure.Plan) -> bool:
        return exposure.setup_possible(found, exposure.check(found, Enrolled()))

    assert possible(plan(public_url=URL))
    assert possible(plan({"address": "unix:/a", "trust": "proxy"}, public_url=URL))
    secret = {"proxy_secret_file": "/s", "proxy_peers": ["127.0.0.1"]}
    assert possible(plan({"address": "127.0.0.1:1", "trust": "proxy", **secret}, public_url=URL))
    assert not possible(plan())  # nothing is wrong
    assert not possible(plan({"address": "192.0.2.10:1", **TLS}, public_url=URL))
    assert not possible(plan({"address": "0.0.0.0:1"}, public_url=URL))  # also plain HTTP
    mixed = plan({"address": "127.0.0.1:1"}, public_url="http://agents.example.com")
    assert not possible(mixed)


def test_the_refusal_text() -> None:
    found = plan({"address": "0.0.0.0:8791"}, {"address": "unix:/a"})
    lines = exposure.refusal(found, exposure.check(found, Enrolled())).split("\n")
    assert lines[0] == (
        "actl: refusing to start: this server would be reachable from the internet "
        "(0.0.0.0:8791, unix:/a)."
    )
    assert any(line.startswith("  fix: ") for line in lines)
    assert any(line.startswith("       or add a passkey") for line in lines)
    assert lines[-1] == "See docs/deploy/README.md, and check with: actl doctor --exposure"


# -- what runtime reads for the pure rules ---------------------------------------------------------


@pytest.mark.parametrize(
    ("web", "needed"),
    [
        ({}, False),
        ({"public_url": URL}, False),
        ({"public_url": f"https://{NAME}"}, True),
        ({"public_url": f"https://{NAME}:443/"}, True),
        ({"public_url": f"https://[{TS6}]"}, True),
        ({"listen": [{"address": "unix:/a", "trust": "tailscale"}]}, True),
        ({"listen": [{"address": f"{TS}:1"}]}, True),
        ({"listen": [{"address": f"[{TS6}]:1"}]}, True),
        ({"listen": [{"address": "0.0.0.0:1"}]}, False),
    ],
)
def test_tailscale_is_asked_only_when_named(web: dict, needed: bool) -> None:
    assert exposure.wants_tailnet(plan(*web.pop("listen", []), **web)) is needed


@pytest.mark.parametrize(
    "status",
    [None, [], {}, {"Self": None}, {"Self": {"TailscaleIPs": "x"}}, {"MagicDNSSuffix": 3}],
)
def test_a_strange_status_gives_nothing(status) -> None:
    assert runtime.tailscale_facts(status) == ((), "")


def test_the_facts_of_a_status() -> None:
    status = {"Self": {"TailscaleIPs": [TS, "junk", 5]}, "MagicDNSSuffix": "a" + TS_DOMAIN}
    assert runtime.tailscale_facts(status) == ((TS,), "a" + TS_DOMAIN)


def test_the_plan_of_a_server_asks_tailscale(monkeypatch) -> None:
    class Client:
        def __init__(self, config) -> None:
            pass

        def status(self) -> dict:
            return {"Self": {"TailscaleIPs": [TS]}, "MagicDNSSuffix": TAILNET}

    settings = Config({"web": {"listen": [{"address": f"{TS}:1"}]}})
    monkeypatch.setattr(runtime, "Tailscale", Client)
    assert runtime.plan_for(settings).cls == "tailnet"

    def broken(self) -> dict:
        raise OSError("no daemon")

    monkeypatch.setattr(Client, "status", broken)
    assert runtime.plan_for(settings).cls == "public"


def test_a_count_that_fails_counts_nothing() -> None:
    def broken() -> Enrolled:
        raise RuntimeError("x")

    found = plan(public_url=URL)
    assert [p.code for p in runtime.problems_of(found, broken)] == ["no_method"]
    assert runtime.problems_of(found, lambda: Enrolled(sso=1)) == []
    assert runtime.problems_of(plan(), broken) == []  # not counted when nothing depends on it


def test_the_proxy_secret_file(tmp_path: Path) -> None:
    path = tmp_path / "secret"
    path.write_text("x" * 32 + "\n")
    path.chmod(0o600)
    assert runtime.read_secret(str(path)) == b"x" * 32
    path.chmod(0o400)
    assert runtime.read_secret(str(path)) == b"x" * 32
    for mode in (0o640, 0o604, 0o620):
        path.chmod(mode)
        with pytest.raises(ValueError, match="0600"):
            runtime.read_secret(str(path))
    path.chmod(0o600)
    path.write_text("  " + "x" * 31 + "\n\n")
    with pytest.raises(ValueError, match="less than 32"):
        runtime.read_secret(str(path))
    path.write_text("x" * 5000)
    with pytest.raises(ValueError, match="more than"):
        runtime.read_secret(str(path))
    for wrong in (tmp_path, tmp_path / "missing"):
        with pytest.raises(ValueError):
            runtime.read_secret(str(wrong))
    os.mkfifo(tmp_path / "pipe", 0o600)
    with pytest.raises(ValueError, match="regular"):
        runtime.read_secret(str(tmp_path / "pipe"))


def test_another_users_secret_is_refused(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "secret"
    path.write_text("x" * 32)
    path.chmod(0o600)
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    with pytest.raises(ValueError):
        runtime.read_secret(str(path))


def test_the_directory_of_a_proxy_socket(tmp_path: Path) -> None:
    directory = tmp_path / "run"
    directory.mkdir(mode=0o750)
    directory.chmod(0o750)
    path = str(directory / "s.sock")
    assert runtime.socket_dir_problem(path) == ""
    for mode in (0o770, 0o702, 0o777):
        directory.chmod(mode)
        assert "not writable" in runtime.socket_dir_problem(path)
    assert runtime.socket_dir_problem(str(tmp_path / "none" / "s.sock"))


def test_bad_hosts_are_bounded_and_cut() -> None:
    state = runtime.AuthRuntime(plan(), stepup=None)  # type: ignore[arg-type]
    for number in range(50):
        state.note_bad_host(f"h{number}" + "x" * 1000, float(number))
    assert len(state.bad_hosts) == runtime.BAD_HOSTS
    assert max(len(host) for host, _ in state.bad_hosts) == runtime.HOST_MAX


@pytest.mark.parametrize(
    "name",
    [
        *("x-who", "x-forwarded-user", "forwarded", "x-real-ip", "x-actl-proxy-secret"),
        *("tailscale-funnel-request", "authorization"),
    ],
)
def test_identity_headers_that_never_reach_a_provider_are_refused(name: str) -> None:
    entry = {"address": "unix:/a", "trust": "proxy", "identity_headers": [name]}
    with pytest.raises(exposure.ExposureError) as caught:
        exposure.parse_listen(entry, own_uid=UID)
    (problem,) = caught.value.problems
    assert problem.code == "identity_header" and name in problem.text


@pytest.mark.parametrize("name", ["remote-user", "x-remote-email", "cf-access-jwt-assertion"])
def test_identity_headers_that_reach_a_provider(name: str) -> None:
    entry = {"address": "unix:/a", "trust": "proxy", "identity_headers": [name]}
    assert exposure.parse_listen(entry, own_uid=UID).identity_headers == (name,)
