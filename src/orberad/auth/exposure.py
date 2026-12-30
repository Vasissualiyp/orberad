"""How exposed a configuration makes the server, and whether it may start like that.

Pure: no file, process or network access. Section 10.6 of docs/interfaces.md holds the rules.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network
from typing import Any

from orberad.kernel.errors import OrberadError

CLASSES = ("local", "tailnet", "lan", "public")  # in order of exposure
TAILNET_V4 = IPv4Network((0x64400000, 10))  # the Tailscale range
TAILNET_V6 = IPv6Network((0xFD7A115CA1E0 << 80, 48))  # the Tailscale IPv6 prefix
_LAN = (
    IPv4Network((0x0A000000, 8)),
    IPv4Network((0xAC100000, 12)),
    IPv4Network((0xC0A80000, 16)),
    IPv4Network((0xA9FE0000, 16)),  # link local
    IPv4Network("192.0.2.0/24"),  # stands for a home address in documentation and tests
    IPv6Network((0xFC << 120, 7)),
    IPv6Network((0xFE80 << 112, 10)),
)
UNIX_PATH_MAX = 104
TRUSTS = ("none", "tailscale", "proxy")
_WORDS = {
    "local": "this computer only",
    "tailnet": "your tailnet",
    "lan": "your local network",
    "public": "the internet",
}
_STRINGS = ("address", "trust", "tls_cert", "tls_key", "group", "proxy_secret_file")
_LISTS = {"peers": int, "proxy_peers": str, "identity_headers": str}
_KEYS = (*_STRINGS, *_LISTS, "proxy_hops")
_V6 = re.compile(r"\[([^\]]*)\]:([0-9]{1,5})\Z")
_V4 = re.compile(r"([^:\[\]]*):([0-9]{1,5})\Z")
_URL = re.compile(r"(https?)://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)(?::([0-9]{1,5}))?/?\Z")
TAILNET_SUFFIX = "ts.net"  # Tailscale's public suffix for machine names (MagicDNS)
_HEADER = re.compile(r"[a-z0-9-]+\Z")
# Headers a proxy or a tunnel sets to say who is calling. Only these can reach a login provider.
IDENTITY_PREFIXES = ("x-forwarded-", "tailscale-", "cf-", "x-auth", "remote-", "x-remote-")
IDENTITY_PREFIXES += ("x-webauth-",)
IDENTITY_NAMES = frozenset({"forwarded", "x-real-ip", "true-client-ip", "x-user", "x-email"})
# Used up by the pipeline itself, so never handed on.
_USED = ("forwarded", "x-real-ip", "x-orberad-proxy-secret", "tailscale-funnel-request")


def claims_identity(name: str) -> bool:
    """Whether a header names the client or the user ("_" read as "-")."""
    name = name.replace("_", "-")
    return name in IDENTITY_NAMES or name.startswith(IDENTITY_PREFIXES)


@dataclass(frozen=True)
class ListenSpec:
    address: str  # as configured
    kind: str  # "tcp" | "unix"
    host: str = ""  # tcp: IP literal, lower-case, no brackets, or "localhost"
    port: int = 0
    path: str = ""  # unix
    trust: str = "none"
    tls_cert: str = ""
    tls_key: str = ""
    peers: tuple[int, ...] = (0,)
    group: str = ""
    proxy_secret_file: str = ""
    proxy_peers: tuple[str, ...] = ()
    proxy_hops: int = 1
    identity_headers: tuple[str, ...] = ()
    cls: str = "local"  # this listener's class


@dataclass(frozen=True)
class Plan:
    listeners: tuple[ListenSpec, ...]
    public_url: str  # "" when unset
    url_class: str  # the class public_url adds; "local" when unset or loopback
    cls: str  # effective class: the most exposed of listeners and url_class
    insecure_lan: bool
    tailnet_ips: tuple[str, ...]  # this machine's Tailscale addresses, as given


@dataclass(frozen=True)
class Enrolled:
    passkey_rp_ids: tuple[str, ...] = ()  # the RP ID of every stored passkey, one entry per passkey
    password: bool = False
    totp: bool = False  # confirmed authenticator secret
    identities: int = 0  # listed identities of registered ambient providers without sso
    sso: int = 0  # ... of registered redirect providers or ones with sso = True
    owner_devices: int = 0  # active owner devices


@dataclass(frozen=True)
class Problem:
    code: str  # stable token (10.6)
    text: str  # what is wrong, one sentence
    fix: str  # what to do: commands or config lines, may span lines


class ExposureError(OrberadError):
    """A configuration the server must not start with."""

    code = "config"

    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__("; ".join(problem.text for problem in problems))
        self.problems = list(problems)


def _bad(code: str, text: str, fix: str) -> ExposureError:
    return ExposureError([Problem(code, text, fix)])


# -- reading a listener ----------------------------------------------------------------------------


def parse_listen(entry: Mapping[str, Any], *, own_uid: int) -> ListenSpec:
    """One [[web.listen]] table; raises ExposureError."""
    fields = _typed(entry)
    address, trust = fields.get("address", ""), fields.get("trust", "none")
    if trust not in TRUSTS:
        raise _bad(
            "trust_unknown",
            f"{address}: trust {trust!r} is not known.",
            'set trust = "none", "tailscale" or "proxy" in this [[web.listen]]',
        )
    if (trust == "tailscale" or "peers" in fields) and own_uid in fields.get("peers", (0,)):
        raise _bad(
            "own_uid",
            f"{address}: peers holds your own user id {own_uid}, which every agent runs as.",
            "set peers to the user id of the Tailscale daemon, normally: peers = [0]",
        )
    if bool(fields.get("tls_cert")) != bool(fields.get("tls_key")):
        raise _bad(
            "tls_pair",
            f"{address}: tls_cert and tls_key only work together.",
            'set both tls_cert = "/path/cert.pem" and tls_key = "/path/key.pem", or neither',
        )
    for network in fields.get("proxy_peers", ()):
        _network(address, network)
    names = tuple(name.lower() for name in fields.pop("identity_headers", ()))
    if not all(map(_HEADER.match, names)):
        raise _broken(address, "identity_headers holds something that is not a header name")
    for name in names:
        if not claims_identity(name) or name in _USED or name.startswith("x-forwarded-"):
            raise _bad(
                "identity_header",
                f"{address}: identity_headers names {name}, which never reaches a sign-in method.",
                "use a header such as remote-user, x-remote-user or x-auth-request-user",
            )
    return ListenSpec(**fields, **_address(address), identity_headers=names)


def _broken(address: object, why: str) -> ExposureError:
    fix = 'write it like: address = "127.0.0.1:8790" or address = "unix:/absolute/path"'
    return _bad("bad_entry", f"[[web.listen]] {address!r}: {why}.", fix)


def _typed(entry: Mapping[str, Any]) -> dict[str, Any]:
    """The keys of the entry, each of its type, lists as tuples."""
    if not isinstance(entry, Mapping) or not isinstance(entry.get("address"), str):
        raise _broken(entry, "it has no address")
    address = entry["address"]
    fields: dict[str, Any] = {}
    for key, value in entry.items():
        if key not in _KEYS:
            raise _broken(address, f"unknown key {key!r}")
        if key in _STRINGS:
            good = isinstance(value, str) and "\0" not in value
        elif key in _LISTS:
            good = isinstance(value, (list, tuple)) and all(type(v) is _LISTS[key] for v in value)
        else:
            good = type(value) is int and value >= 1
        if not good:
            raise _broken(address, f"{key} has a wrong value")
        fields[key] = tuple(value) if key in _LISTS else value
    return fields


def _network(address: str, text: str) -> None:
    try:
        ip_network(text, strict=False)
    except ValueError:
        raise _broken(address, f"proxy_peers: {text!r} is not an address or network") from None


def _address(address: str) -> dict[str, Any]:
    """kind, host, port and path of an address."""
    if address.startswith("unix:"):
        path = address[len("unix:") :]
        length = len(path.encode("utf-8", "surrogatepass"))
        if not path.startswith("/") or "\0" in path or length >= UNIX_PATH_MAX:
            raise _broken(address, "the socket path must be absolute and short")
        return {"kind": "unix", "path": path}
    found = _V6.match(address) or _V4.match(address)
    if not found:
        raise _broken(address, 'it is not "host:port", "[IPv6]:port" or "unix:/path"')
    host, port, bracketed = found[1], int(found[2]), address.startswith("[")
    if not 0 < port <= 65535:
        raise _broken(address, "the port must be 1 to 65535")
    literal, percent, zone = host.partition("%")
    literal = literal.lower()
    parsed = _ip(literal)
    name = literal == "localhost" and not percent and not bracketed
    wrong = parsed is None or (parsed.version == 6) != bracketed or (percent and not bracketed)
    if wrong and not name:
        raise _bad(
            "hostname",
            f"{address}: a name cannot be listened on, only an address or localhost.",
            'use the address itself, for example address = "127.0.0.1:8790"',
        )
    return {"kind": "tcp", "host": literal + percent + zone, "port": port}


# -- classes ---------------------------------------------------------------------------------------


def _ip(host: str) -> IPv4Address | IPv6Address | None:
    """An IP literal without its zone, an IPv4-mapped one as IPv4; None for anything else."""
    try:
        found = ip_address(host.partition("%")[0])
    except ValueError:
        return None
    if isinstance(found, IPv6Address):
        return found.ipv4_mapped or IPv6Address(int(found))
    return found


def _tailnet_range(found: IPv4Address | IPv6Address) -> bool:
    return found in TAILNET_V4 or found in TAILNET_V6


def _own(found: IPv4Address | IPv6Address, tailnet_ips: Collection[str]) -> bool:
    return _tailnet_range(found) and found in {_ip(text) for text in tailnet_ips}


def address_class(host: str, tailnet_ips: Collection[str]) -> str:
    """The class of an IP literal or "localhost"."""
    if host.lower() == "localhost":
        return "local"
    found = _ip(host)
    if found is None:
        raise ValueError(f"not an address: {host!r}")
    if found.is_loopback:
        return "local"
    if found.is_unspecified:
        return "public"
    if _tailnet_range(found):
        return "tailnet" if _own(found, tailnet_ips) else "public"
    return "lan" if any(found in network for network in _LAN) else "public"


def _split_url(public_url: str) -> tuple[str, str]:
    """(scheme, host lower-case without brackets and final dot) of web.public_url."""
    found = _URL.match(public_url)
    host = found[2].lower().strip("[]").rstrip(".") if found else ""
    port = int(found[3]) if found and found[3] else 1
    if not found or not host or not 0 < port <= 65535 or (found[2][0] == "[" and not _ip(host)):
        raise _bad(
            "url_scheme",
            f"web.public_url {public_url!r} is not http(s)://host[:port].",
            'set it like: public_url = "https://agents.example.com" under [web]',
        )
    return found[1], host


def _loopback_name(host: str) -> bool:
    found = _ip(host)
    return host == "localhost" or bool(found and found.is_loopback)


def url_class(public_url: str, tailnet_ips: Collection[str], magic_suffix: str = "") -> str:
    """The class web.public_url adds; raises ExposureError when it is not a URL."""
    if not public_url:
        return "local"
    host = _split_url(public_url)[1]
    if _loopback_name(host):
        return "local"
    found = _ip(host)
    suffix = magic_suffix.lower().strip(".") or TAILNET_SUFFIX
    if host.endswith(f".{suffix}") or (found and _own(found, tailnet_ips)):
        return "tailnet"
    return address_class(host, tailnet_ips) if found else "public"


def _most(classes: Sequence[str]) -> str:
    return max(classes, key=CLASSES.index)


def _own_class(spec: ListenSpec, tailnet_ips: Collection[str]) -> str:
    """The class of the address alone: what plain HTTP on it would reach."""
    return "local" if spec.kind == "unix" else address_class(spec.host, tailnet_ips)


def _listener_class(spec: ListenSpec, tailnet_ips: Collection[str], from_url: str) -> str:
    if spec.trust == "tailscale":
        return "tailnet"
    own = _own_class(spec, tailnet_ips)
    return _most((own, from_url)) if spec.trust == "proxy" else own


def classify(
    config: Any,
    *,
    port: int | None = None,
    tailnet_ips: Collection[str] = (),
    magic_suffix: str = "",
    own_uid: int,
) -> Plan:
    """The plan of a configuration; raises ExposureError."""
    if port is None:
        port = config.get("web.port")
    if port is not None and (type(port) is not int or not 0 <= port <= 65535):
        raise _bad("bad_entry", f"not a port: {port!r}.", "use --port with a number up to 65535")
    entries = config.get("web.listen", [])
    if not isinstance(entries, (list, tuple)) or not entries:
        raise _bad(
            "bad_entry",
            "web.listen is empty: there is nothing to listen on.",
            'add [[web.listen]] with address = "127.0.0.1:8790"',
        )
    specs = [parse_listen(entry, own_uid=own_uid) for entry in entries]
    if port is not None:  # replaces the first TCP port; the address, and so the class, stays
        first = next((n for n, spec in enumerate(specs) if spec.kind == "tcp"), None)
        if first is not None:
            specs[first] = replace(specs[first], port=port)
    public_url = config.get("web.public_url") or ""
    from_url = url_class(public_url, tailnet_ips, magic_suffix)
    specs = [replace(s, cls=_listener_class(s, tailnet_ips, from_url)) for s in specs]
    return Plan(
        listeners=tuple(specs),
        public_url=public_url,
        url_class=from_url,
        cls=_most([from_url, *(spec.cls for spec in specs)]),
        insecure_lan=config.get("web.insecure_lan") is True,
        tailnet_ips=tuple(tailnet_ips),
    )


# -- the check -------------------------------------------------------------------------------------


def _listener_problems(spec: ListenSpec, plan: Plan) -> list[Problem]:
    where, found = spec.address, []

    def problem(code: str, text: str, fix: str) -> None:
        found.append(Problem(code, f"{where}: {text}", fix))

    tls = bool(spec.tls_cert)
    certificate = 'add tls_cert = "/path/cert.pem" and tls_key = "/path/key.pem" to this listener'
    if spec.trust == "tailscale" and spec.kind == "tcp":
        address = _ip(spec.host)
        if not (address and _own(address, plan.tailnet_ips)):
            problem(
                "tailscale_address",
                'trust "tailscale" needs one of this machine\'s Tailscale addresses.',
                "use an address that `tailscale ip` prints, or a unix socket with tailscale serve",
            )
        if not tls:
            problem("tailscale_https", "Tailscale sign-in needs TLS.", certificate)
    elif spec.trust == "tailscale":
        if not (plan.public_url.startswith("https://") and plan.url_class == "tailnet"):
            problem(
                "tailscale_https",
                "Tailscale sign-in needs the HTTPS name of this machine in web.public_url.",
                'set under [web]: public_url = "https://<machine>.<tailnet>.ts.net"',
            )
    elif spec.trust == "proxy":
        if not plan.public_url:
            problem(
                "proxy_url",
                "a proxy listener needs the address browsers use.",
                'set under [web]: public_url = "https://agents.example.com"',
            )
        if spec.kind == "tcp" and not (spec.proxy_secret_file and spec.proxy_peers):
            problem(
                "proxy_proof",
                "a proxy over TCP must be proven by its address and a secret.",
                'add proxy_secret_file = "/path/secret" and proxy_peers = ["127.0.0.1"],'
                ' or use address = "unix:/path/proxy.sock"',
            )
    # Plain HTTP is judged by the address: a proxy's TLS covers the way from the browser to it.
    own = "tailnet" if spec.trust == "tailscale" else _own_class(spec, plan.tailnet_ips)
    if spec.kind == "tcp" and not tls:
        other = f"{certificate},\nor listen on a unix socket or 127.0.0.1 behind a TLS proxy"
        if own == "public":
            problem("plain_public", "plain HTTP would be open to the internet.", other)
        elif own == "tailnet":
            problem("plain_tailnet", "the tailnet needs HTTPS too.", other)
        elif own == "lan" and not plan.insecure_lan:
            problem(
                "plain_lan",
                "plain HTTP on the local network can be read by others.",
                f"{certificate},\nor accept it with insecure_lan = true under [web]",
            )
    return found


def _no_method(plan: Plan, enrolled: Enrolled) -> Problem | None:
    host = _split_url(plan.public_url)[1] if plan.public_url else ""
    fitting = (
        bool(host) and _ip(host) is None and host in {r.lower() for r in enrolled.passkey_rp_ids}
    )
    known = fitting or enrolled.identities >= 1
    if plan.cls == "tailnet":
        enough = known or enrolled.owner_devices >= 1
        fix = (
            "run: orberad web login add tailscale --me\n"
            "or pair a device first while listening on localhost: orberad web pair"
        )
    elif plan.cls == "lan":
        enough = known or enrolled.password or enrolled.sso >= 1 or enrolled.owner_devices >= 1
        fix = "pair a device: orberad web pair\nor set a password: orberad web login add password"
    else:
        enough = fitting or (enrolled.password and enrolled.totp) or enrolled.sso >= 1
        where = plan.public_url or "the https address you set as web.public_url"
        fix = (
            "run in this terminal: orberad web login add password --totp\n"
            "or add a passkey: listen on 127.0.0.1 or a unix socket behind your proxy,\n"
            f"run `orberad web serve --setup` and open the link it prints at {where}"
        )
    if plan.cls == "local" or enough:
        return None
    return Problem("no_method", f"No sign-in method fits {_WORDS[plan.cls]}.", fix)


def check(plan: Plan, enrolled: Enrolled) -> list[Problem]:
    """[] means the server may start."""
    found = [p for spec in plan.listeners for p in _listener_problems(spec, plan)]
    if plan.insecure_lan and plan.cls == "public":
        found.append(
            Problem(
                "insecure_scope",
                "insecure_lan is only for a local network, and this server reaches further.",
                "remove insecure_lan from [web] and use HTTPS",
            )
        )
    if plan.public_url:
        scheme, host = _split_url(plan.public_url)
        lan_http = plan.cls == "lan" and plan.insecure_lan
        if scheme == "http" and not _loopback_name(host) and not lan_http:
            found.append(
                Problem(
                    "url_scheme",
                    f"web.public_url {plan.public_url} must be https.",
                    f'set under [web]: public_url = "https://{plan.public_url[7:]}"',
                )
            )
    missing = _no_method(plan, enrolled)
    return [*found, missing] if missing else found


def setup_possible(plan: Plan, problems: Sequence[Problem]) -> bool:
    return (
        bool(problems)
        and all(problem.code == "no_method" for problem in problems)
        and all(_own_class(spec, plan.tailnet_ips) == "local" for spec in plan.listeners)
    )


def wants_tailnet(plan: Plan) -> bool:
    """Whether the plan depends on this machine's Tailscale addresses: a listener trusts it, an
    address or the public URL is in its ranges, or the URL is a name under its suffix."""
    named = _split_url(plan.public_url)[1] if plan.public_url else ""
    hosts = [named, *(s.host for s in plan.listeners if s.kind == "tcp")]
    return (
        any(s.trust == "tailscale" for s in plan.listeners)
        or any((a := _ip(h)) is not None and _tailnet_range(a) for h in hosts)
        or named.endswith("." + TAILNET_SUFFIX)
    )


def problem_lines(problems: Sequence[Problem]) -> list[str]:
    """Each problem and, indented, its fix."""
    lines = []
    for problem in problems:
        lines.append(problem.text)
        lines.append("  fix: " + problem.fix.replace("\n", "\n       "))
    return lines


def refusal(plan: Plan, problems: Sequence[Problem]) -> str:
    """The text printed before exit 2."""
    listed = ", ".join(spec.address for spec in plan.listeners)
    if plan.public_url:
        listed += f", as {plan.public_url}"
    first = f"orberad: refusing to start: this server would be reachable from {_WORDS[plan.cls]}"
    lines = [f"{first} ({listed}).", *problem_lines(problems)]
    if wants_tailnet(plan) and not plan.tailnet_ips:
        lines.append(
            "Note: `tailscale status` gave no address of this machine (it failed, or Tailscale is"
            " down), so no address counts as your tailnet."
        )
    lines.append("See docs/deploy/README.md, and check with: orberad doctor --exposure")
    return "\n".join(lines)
