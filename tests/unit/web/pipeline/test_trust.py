"""The proof of a listener, and what is believed with and without it."""

import dataclasses
import inspect
import ipaddress
import os

import pytest

from agentctl_core.auth.exposure import TAILNET_V4, TAILNET_V6
from agentctl_core.testing.web import exchange, fake_context
from agentctl_core.web.pipeline import client, handler, host, listener, run, trust

PUBLIC = "https://agents.example.com"
PEER = str(TAILNET_V4[7])
OWN = str(TAILNET_V4[1])
SECRET = b"s" * 40
UID = os.getuid()
SERVE = run.Listener("ts", "tailscale", "", 0, unix="/tmp/ts.sock", peers=(0,))
DIRECT = run.Listener("direct", "tailscale", OWN, 443, tls=True)
UNIX_PROXY = run.Listener("proxy", "proxy", "", 0, unix="/tmp/p.sock", proxy=run.ProxyProof(hops=1))
TCP_PROXY = run.Listener(
    "tcp-proxy",
    "proxy",
    "192.0.2.10",
    8790,
    proxy=run.ProxyProof(
        secret=SECRET,
        peers=(ipaddress.ip_network("192.0.2.0/28"),),
        identity_headers=("remote-user", "x-forwarded-user"),
    ),
)
SERVED = {
    "host": "localhost",
    "x-forwarded-host": "agents.example.com",
    "x-forwarded-proto": "https",
    "x-forwarded-for": PEER,
    "tailscale-user-login": "alice@example.com",
    "tailscale-user-name": "Alice",
}
PROXIED = {
    "host": "agents.example.com",
    "x-forwarded-for": "198.51.100.7, 203.0.113.9",
    "x-actl-proxy-secret": SECRET.decode(),
    "remote-user": "alice",
    "cf-access-jwt-assertion": "forged",
}


def _go(where, headers, *, uid=None, peer="192.0.2.5", repeated=(), public=PUBLIC, port=50000):
    """The exchange after listener, host and client stages, and the refusal if one came."""
    ex = exchange(
        headers=headers,
        listener=where,
        peer=peer,
        peer_uid=uid,
        peer_port=port,
        repeated=repeated,
        context=fake_context(public_url=public),
    )
    ex.headers = dict(headers)  # without the default Host
    ex.headers.setdefault("host", "127.0.0.1:8790")
    object.__setattr__(ex.scope, "headers", dict(ex.headers))
    for stage in (listener.stage, host.stage, client.stage):
        if (refused := stage(ex)) is not None:
            return ex, refused
    return ex, None


def _identity(headers: dict) -> dict:
    return {k: v for k, v in headers.items() if client.claims_identity(k)}


# -- the serve path ----------------------------------------------------------------------------


def test_the_daemon_is_believed() -> None:
    ex, refused = _go(SERVE, SERVED, uid=0, peer="unix")
    assert refused is None
    assert (ex.trust, ex.client, ex.client_port, ex.origin) == ("tailscale", PEER, 0, PUBLIC)
    assert _identity(ex.headers) == {
        "tailscale-user-login": "alice@example.com",
        "tailscale-user-name": "Alice",
    }


@pytest.mark.parametrize("uid", [UID, None, 4242])
def test_own_uid_on_tailscale_socket(uid) -> None:
    sent = {**SERVED, "host": "localhost", "x_actl_proxy_secret": "x"}
    ex, refused = _go(SERVE, sent, uid=uid, peer="unix")
    assert refused is None
    assert (ex.trust, ex.client, ex.origin) == ("none", "unix", "http://localhost")
    assert _identity(ex.headers) == {}
    assert "x_actl_proxy_secret" not in ex.headers


def test_an_injected_peer_uid_proves_even_the_own_uid() -> None:
    proven = dataclasses.replace(SERVE, peers=(UID,))
    assert _go(proven, SERVED, uid=UID, peer="unix")[0].trust == "tailscale"


@pytest.mark.parametrize(
    "change",
    [
        {"x-forwarded-host": None},
        {"x-forwarded-host": "localhost"},
        {"x-forwarded-host": "agents.example.com.evil.example.com"},
        {"x-forwarded-host": "agents.example.com:8443"},
        {"x-forwarded-host": "agents.example.com, agents.example.com"},
        {"x-forwarded-proto": "http"},
        {"x-forwarded-proto": None},
    ],
)
def test_the_serve_path_needs_the_public_host_and_https(change: dict) -> None:
    sent = {k: v for k, v in {**SERVED, **change}.items() if v is not None}
    _, refused = _go(SERVE, sent, uid=0, peer="unix")
    assert refused is not None and refused.status == 421


def test_the_serve_path_without_a_public_url_or_with_a_plain_one_is_refused() -> None:
    for public in (None, "http://agents.example.com"):
        assert _go(SERVE, SERVED, uid=0, peer="unix", public=public)[1].status == 421


@pytest.mark.parametrize(
    "chain",
    [
        None,
        "",
        f"{PEER}, {PEER}",
        "192.0.2.1",
        "127.0.0.1",
        f"{PEER}:4000",
        f"[{TAILNET_V6[1]}]",
        f"{TAILNET_V6[1]}%eth0",
        "unknown",
    ],
)
def test_the_serve_path_takes_exactly_one_tailnet_address(chain) -> None:
    sent = {**SERVED, "x-forwarded-for": chain}
    if chain is None:
        del sent["x-forwarded-for"]
    _, refused = _go(SERVE, sent, uid=0, peer="unix")
    assert refused is not None and refused.status == 400


def test_a_tailnet_v6_and_a_mapped_address() -> None:
    for chain, seen in ((str(TAILNET_V6[5]), str(TAILNET_V6[5])), (f"::ffff:{PEER}", PEER)):
        ex, _ = _go(SERVE, {**SERVED, "x-forwarded-for": chain}, uid=0, peer="unix")
        assert ex.client == seen


# -- the direct path ---------------------------------------------------------------------------


def test_the_direct_path_takes_the_socket_peer_and_no_header() -> None:
    sent = {"host": f"{OWN}:443", "tailscale-user-login": "x", "x-forwarded-for": "192.0.2.1"}
    ex, refused = _go(DIRECT, sent, peer=PEER, port=40123)
    assert refused is None
    assert (ex.trust, ex.client, ex.client_port) == ("tailscale", PEER, 40123)
    assert ex.origin == f"https://{OWN}"
    assert _identity(ex.headers) == {}


@pytest.mark.parametrize(
    ("where", "peer"), [(DIRECT, OWN), (dataclasses.replace(DIRECT, tls=False), PEER)]
)
def test_the_direct_path_is_not_proven_from_here_or_without_tls(where, peer: str) -> None:
    ex, _ = _go(where, {"host": f"{OWN}:443"}, peer=peer, public=f"https://{OWN}")
    assert (ex.trust, ex.client_port) == ("none", 0)


# -- proxies -----------------------------------------------------------------------------------


def test_a_proxy_socket_gives_the_last_address_and_the_listed_headers() -> None:
    where = dataclasses.replace(UNIX_PROXY, proxy=run.ProxyProof(identity_headers=("remote-user",)))
    ex, refused = _go(where, PROXIED, peer="unix")
    assert refused is None
    assert (ex.trust, ex.client, ex.origin) == ("proxy", "203.0.113.9", PUBLIC)
    assert _identity(ex.headers) == {"remote-user": "alice"}
    assert "x-actl-proxy-secret" not in ex.headers


def test_x_forwarded_headers_are_deleted_even_when_listed() -> None:
    sent = {**PROXIED, "x-forwarded-user": "alice", "forwarded": "for=x", "x-real-ip": "1"}
    ex, _ = _go(TCP_PROXY, sent)
    assert _identity(ex.headers) == {"remote-user": "alice"}


@pytest.mark.parametrize("name", ["remote_user", "x-remote-user"])
def test_a_header_that_is_not_listed_by_its_exact_name_is_dropped(name: str) -> None:
    sent = {k: v for k, v in PROXIED.items() if k != "remote-user"}
    ex, _ = _go(TCP_PROXY, {**sent, name: "mallory"})
    assert _identity(ex.headers) == {}


def test_hops_count_from_the_end() -> None:
    where = dataclasses.replace(UNIX_PROXY, proxy=run.ProxyProof(hops=2))
    assert _go(where, PROXIED, peer="unix")[0].client == "198.51.100.7"
    _, refused = _go(where, {**PROXIED, "x-forwarded-for": "192.0.2.1"}, peer="unix")
    assert refused.status == 400


@pytest.mark.parametrize(
    "chain",
    [
        "192.0.2.1, junk",
        "192.0.2.1,",
        "192.0.2.1:80",
        "[2001:db8::1]",
        "example.com",
        ",".join(["192.0.2.1"] * 21),
        "192.0.2.1," + " " * 1000 + "192.0.2.2",
    ],
)
def test_a_bad_chain_is_400(chain: str) -> None:
    _, refused = _go(UNIX_PROXY, {**PROXIED, "x-forwarded-for": chain}, peer="unix")
    assert refused is not None and refused.status == 400
    assert b'"bad_request"' in refused.body


def test_no_chain_at_all_is_400() -> None:
    sent = {k: v for k, v in PROXIED.items() if k != "x-forwarded-for"}
    assert _go(UNIX_PROXY, sent, peer="unix")[1].status == 400


def test_the_tcp_proxy_needs_both_the_address_and_the_secret() -> None:
    ex, refused = _go(TCP_PROXY, PROXIED)
    assert refused is None and ex.client == "203.0.113.9"
    assert _go(TCP_PROXY, PROXIED, peer="::ffff:192.0.2.5")[1] is None
    wrong = {**PROXIED, "x-actl-proxy-secret": "s" * 39 + "t"}
    missing = {k: v for k, v in PROXIED.items() if k != "x-actl-proxy-secret"}
    for headers, peer in ((wrong, "192.0.2.5"), (missing, "192.0.2.5"), (PROXIED, "192.0.2.200")):
        ex, refused = _go(TCP_PROXY, headers, peer=peer)
        assert refused is not None and refused.status == 403 and b'"untrusted"' in refused.body
        assert ex.trust == "none"


@pytest.mark.parametrize(
    "proof",
    [
        None,
        run.ProxyProof(),
        run.ProxyProof(secret=SECRET),
        run.ProxyProof(peers=(ipaddress.ip_network("192.0.2.0/24"),)),
    ],
)
def test_an_incomplete_tcp_proof_never_proves(proof) -> None:
    where = dataclasses.replace(TCP_PROXY, proxy=proof)
    sent = {**PROXIED, "x-actl-proxy-secret": ""}
    assert _go(where, sent)[1].status == 403


def test_a_proxy_must_name_the_public_host() -> None:
    for sent, status in (
        ({"host": "localhost"}, 421),
        ({"host": "localhost", "x-forwarded-host": "agents.example.com"}, None),
        ({"host": "agents.example.com:443"}, None),
        ({"host": "agents.example.com:8443"}, 421),
    ):
        _, refused = _go(UNIX_PROXY, {**PROXIED, **sent}, peer="unix")
        assert (refused.status if refused else None) == status, sent


def test_a_proxy_may_leave_the_port_out_of_the_host() -> None:
    public = "https://agents.example.com:8443"
    ex, refused = _go(UNIX_PROXY, PROXIED, peer="unix", public=public)
    assert refused is None and ex.origin == public


def test_a_refused_host_is_remembered() -> None:
    ex, refused = _go(SERVE, {**SERVED, "x-forwarded-host": "other.example.com"}, uid=0)
    assert refused.status == 421
    assert [name for name, _ in ex.app.auth.bad_hosts] == ["other.example.com"]
    ex, _ = _go(UNIX_PROXY, {**PROXIED, "host": "other.example.com"}, peer="unix")
    assert ex.app.auth.bad_hosts[0][0] == "other.example.com"


# -- refused on every listener -----------------------------------------------------------------

EVERY = [run.Listener("tcp", "none", "127.0.0.1", 8790), SERVE, DIRECT, UNIX_PROXY, TCP_PROXY]


@pytest.mark.parametrize("where", EVERY, ids=lambda item: item.tag)
@pytest.mark.parametrize(
    "name", ["tailscale-funnel-request", "tailscale_funnel_request", "tailscale-funnel_request"]
)
def test_funnel_is_refused_everywhere_proven_or_not(where, name: str) -> None:
    proven = dataclasses.replace(where, peers=(UID,)) if where is SERVE else where
    for value in ("?1", "", "?0"):
        _, refused = _go(proven, {**PROXIED, name: value}, uid=UID)
        assert refused is not None and refused.status == 403 and b'"funnel"' in refused.body


@pytest.mark.parametrize("where", EVERY, ids=lambda item: item.tag)
@pytest.mark.parametrize(
    "name",
    ["host", "x-forwarded-for", "tailscale-user-login", "cf-access-jwt-assertion",
     "x-actl-proxy-secret", "forwarded", "x-real-ip", "remote-user"],
)  # fmt: skip
def test_a_repeated_header_about_the_caller_is_400(where, name: str) -> None:
    _, refused = _go(where, PROXIED, uid=0, repeated=(name,))
    assert refused is not None and refused.status == 400
    assert b"repeated" in refused.body


def test_a_repeated_listed_header_is_400_and_other_repeats_are_not() -> None:
    where = dataclasses.replace(UNIX_PROXY, proxy=run.ProxyProof(identity_headers=("x-who",)))
    assert _go(where, PROXIED, peer="unix", repeated=("x-who",))[1].status == 400
    assert _go(where, PROXIED, peer="unix", repeated=("accept",))[1] is None


# -- what login providers are told -------------------------------------------------------------


def test_the_login_context_of_a_served_request() -> None:
    ex, _ = _go(SERVE, {**SERVED, "user-agent": "u" * 300}, uid=0, peer="unix")
    ctx = trust.login_context(ex)
    assert (ctx.public_origin, ctx.secure, ctx.rp_id) == (PUBLIC, True, "agents.example.com")
    assert (ctx.listener, ctx.trust, ctx.client, ctx.client_port) == ("ts", "tailscale", PEER, 0)
    assert (ctx.exposure, ctx.instance, len(ctx.user_agent)) == ("local", "0123456789ab", 200)
    assert set(ctx.headers) == {"tailscale-user-login", "tailscale-user-name"}


@pytest.mark.parametrize(
    ("origin", "secure", "rp_id"),
    [
        ("http://localhost:8790", True, "localhost"),
        ("http://127.0.0.1:8790", True, ""),
        ("http://[::1]:8790", True, ""),
        ("http://192.0.2.10:8790", False, ""),
        ("http://box1.example.com:8790", False, "box1.example.com"),
        ("https://agents.example.com", True, "agents.example.com"),
    ],
)
def test_secure_and_rp_id_follow_the_origin(origin: str, secure: bool, rp_id: str) -> None:
    ex = exchange()
    ex.origin = origin
    ctx = trust.login_context(ex)
    assert (ctx.secure, ctx.rp_id) == (secure, rp_id)


@pytest.mark.parametrize(
    ("where", "sent", "uid"), [(SERVE, SERVED, 0), (UNIX_PROXY, PROXIED, None), (DIRECT, {}, None)]
)
def test_the_routes_tell_providers_the_same(where, sent: dict, uid) -> None:
    from agentctl_core.web.routes import login

    if "planned:" in inspect.getsource(login.state):
        pytest.skip("the login routes of this tree do not fill the context yet")
    ex, refused = _go(where, sent or {"host": f"{OWN}:443"}, uid=uid, peer=PEER)
    assert refused is None
    assert login.context(handler.request(ex)) == trust.login_context(ex)
