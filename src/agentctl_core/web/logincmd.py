"""`actl web login`: the sign-in methods, from a shell on the host.

Whoever runs this can read the state directory, so no further proof is asked; an agent is refused
everything that changes something. Passwords come from the terminal or standard input only.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from dataclasses import replace
from typing import TYPE_CHECKING, Any, TextIO
from urllib.parse import urlsplit

from agentctl_core.agents import rails
from agentctl_core.auth import clean_name, exposure, runtime, totp
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.login import LoginService, configured, counted_as
from agentctl_core.auth.pairing import Pairing
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.stepup import StepUp
from agentctl_core.auth.tailscale import TailscaleError
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.codec import to_dict

if TYPE_CHECKING:
    from agentctl_core.kernel.boot import Booted

OWN = ("pair", "passkey", "password")  # ids that no identity can be listed for by hand
WORDS = {"local": "this computer", "tailnet": "your tailnet"}
WORDS |= {"lan": "your local network", "public": "the internet"}
SUBJECT_MAX = 512
LINE_MAX = 8192
TRY_S = 600.0  # how long `try` shows a button


TEXTS = {  # command -> its help and its positional arguments
    "list": ("methods, identities, blocked devices and exposure", ()),
    "add password": ("set or replace the password", ()),
    "add totp": ("ask for an authenticator code with the password", ()),
    "add tailscale": ("let a Tailscale user sign in", ()),
    "add identity": ("let an identity of another provider sign in", ("provider", "subject")),
    "remove password": ("remove the password", ()),
    "remove totp": ("stop asking for the authenticator code", ()),
    "remove passkey": ("remove a passkey, named by its id in `list`", ("id",)),
    "remove tailscale": ("remove a Tailscale user", ("subject",)),
    "remove identity": ("remove an identity", ("provider", "subject")),
    "recovery": ("new recovery codes; the old ones stop working", ()),
    "unblock": ("allow a blocked device again", ()),
    "forget": ("ask again for a confirmation on a machine", ("provider", "hint")),
    "try": ("show the button of a method for 10 minutes; lets nobody in", ("provider",)),
    "code": ("a code that proves in the browser that it is you", ()),
}


def configure(commands: argparse._SubParsersAction) -> None:
    """Add the `login` parser to the subcommands of `actl web`."""
    login = commands.add_parser("login", help="sign-in methods")
    verbs = login.add_subparsers(dest="login_command", metavar="COMMAND")
    groups, parsers = {}, {}
    for command, (text, positionals) in TEXTS.items():
        verb, _, what = command.partition(" ")
        if what and verb not in groups:
            group = verbs.add_parser(verb, help=f"{verb} a sign-in method")
            groups[verb] = group.add_subparsers(dest="what", required=True, metavar="WHAT")
        parser = (groups[verb] if what else verbs).add_parser(what or verb, help=text)
        # SUPPRESS: a --json given before the subcommand is not overwritten.
        parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        for name in positionals:
            parser.add_argument(name)
        parsers[command] = parser
    password = parsers["add password"]
    password.add_argument("--totp", action="store_true", help="with a new authenticator code")
    password.add_argument("--password-stdin", action="store_true", help="first line of stdin")
    password.add_argument("--yes", action="store_true", help="replace without asking")
    who = parsers["add tailscale"].add_mutually_exclusive_group(required=True)
    who.add_argument("--me", action="store_true", help="the user this computer belongs to")
    who.add_argument("subject", nargs="?", help="the numeric user id")
    for command in ("add tailscale", "add identity"):
        parsers[command].add_argument("--label", default="", help="a name to recognise it by")
    unblock = parsers["unblock"]
    unblock.add_argument("provider", nargs="?")
    unblock.add_argument("hint", nargs="?")
    unblock.add_argument("--all", action="store_true")


class _Host:
    """The login objects of this process, and how it talks to the person."""

    def __init__(self, booted: Booted, args: argparse.Namespace, out: TextIO) -> None:
        paths, clock = booted.paths, booted.clock
        self.paths, self.config, self.clock = paths, booted.config, clock
        self.args, self.out = args, out
        # With --json standard output carries the result alone.
        self.talk = sys.stderr if args.json else out
        items = booted.points.items("core.login_providers")
        self.providers = {p.id: p for p in items}
        journal = Journal(paths.journal_dir, clock=clock)
        self.sessions = SessionStore(paths, config=booted.config, clock=clock, journal=journal)
        self.identities = Identities(paths, clock=clock)
        self.audit = Audit(paths, clock=clock)
        window = booted.config.get("web.session.step_up_s", 600.0)
        self.stepup = StepUp(paths, clock=clock, window=window)
        pairing = Pairing(paths, clock=clock)
        self.login = LoginService(
            self.sessions, pairing, self.identities, self.audit, items, stepup=self.stepup
        )

    def provider(self, provider_id: str) -> Any:
        if provider_id not in self.providers:
            raise NotFound(f"there is no sign-in method {provider_id!r} here")
        return self.providers[provider_id]

    def say(self, text: str, end: str = "\n") -> None:
        print(text, end=end, file=self.talk, flush=True)

    def ask(self, prompt: str) -> str:
        self.say(prompt, end="")
        return sys.stdin.readline(LINE_MAX).strip()

    def note(self, action: str, **args: Any) -> None:
        self.audit.write(f"login.{action}", result="ok", actor=rails.cli_actor(), args=args)

    def done(self, data: dict[str, Any], *lines: str) -> int:
        for line in [json.dumps(data)] if self.args.json else lines:
            print(line, file=self.out)
        return 0

    def sign_out(self, method: str, subject: str | None = None) -> list[Any]:
        return self.login.revoke_method(method, subject)


def run(args: argparse.Namespace, out: TextIO) -> int:
    args.json = getattr(args, "json", False)
    verb = args.login_command = args.login_command or "list"  # bare `actl web login` only reads
    if verb != "list":
        actor = rails.cli_actor()
        if actor.agent:
            Audit(args.booted.paths).write(
                f"login.{verb}", result="denied", actor=actor, code="inside_agent"
            )
            raise Refused("inside_agent", "an agent cannot do this; ask the person")
    host = _Host(args.booted, args, out)
    if verb == "add":
        if args.what == "password":
            return _add_password(host)
        if args.what == "totp":
            return _add_totp(host)
        return _add_identity(host)
    commands = {"list": _list, "remove": _remove, "recovery": _recovery}
    return (commands | {"unblock": _unblock, "forget": _forget, "code": _code, "try": _try})[verb](
        host
    )


def _new_password(host: _Host) -> str:
    if host.args.password_stdin:
        return sys.stdin.readline(LINE_MAX).removesuffix("\n").removesuffix("\r")
    if not sys.stdin.isatty():
        raise Refused("bad_request", "Give the password on a terminal, or use --password-stdin.")
    first = getpass.getpass("New password: ")
    if getpass.getpass("Repeat it: ") != first:
        raise Refused("bad_request", "The two passwords differ.")
    return first


def _new_authenticator(host: _Host) -> tuple[str, str]:
    """A new secret, once a code from the app has shown that the app has it."""
    from agentctl_core.web.cmd import show_qr  # web.cmd imports this module

    secret = totp.new_secret()
    grouped = " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))
    name = urlsplit(host.config.get("web.public_url") or "").hostname or "localhost"
    host.say(f"Scan this with an authenticator app, or type the secret: {grouped}")
    show_qr(totp.uri(secret, f"owner@{name}"), host.talk, None)
    for _ in range(3):
        code = host.ask("Code from the app: ").replace(" ", "")
        if totp.match(secret, code, host.clock.now(), -1) is not None:
            return secret, code
        host.say("That code is not right. Check the time on your phone.")
    raise Refused("confirm_required", "three codes were not right; nothing changed")


def _recovery_lines(codes: list[str]) -> list[str]:
    head = "Recovery codes (each works once instead of the authenticator code; shown only now):"
    return [head, *("  " + "  ".join(codes[i : i + 2]) for i in range(0, len(codes), 2))]


def _add_password(host: _Host) -> int:
    provider = host.provider("password")
    state = provider.state()
    if state["set"] and not host.args.yes:
        if host.args.password_stdin or not sys.stdin.isatty():
            raise Refused("confirm_required", "a password is set; add --yes to replace it")
        if host.ask("Replace the password? [y/N] ").lower() not in ("y", "yes"):
            raise Refused("confirm_required", "nothing changed")
    password = provider.check(_new_password(host))
    # A new password never turns the authenticator code off: only `remove totp` does.
    second, otp = "keep" if state["totp"] else "off", None
    if host.args.totp:
        second, otp = _new_authenticator(host)
    result = provider.set_password(password, totp=second, otp=otp)
    host.identities.add("password", "owner", label="Password", by="cli")
    gone = host.sign_out("password") if state["set"] else []
    host.note("add", method="password", totp=result["totp"], signed_out=len(gone))
    if result["totp"]:
        lines = ["Password and authenticator code are on."]
    else:
        lines = [
            "Password is on.",
            "A server reachable from the internet also needs: actl web login add totp",
        ]
    if result["recovery"]:
        lines += _recovery_lines(result["recovery"])
    if gone:
        lines.append(f"{len(gone)} devices that signed in with the old password were signed out.")
    extra = {"recovery": result["recovery"]} if result["recovery"] else {}
    return host.done({"subject": "owner", **extra}, *lines)


def _add_totp(host: _Host) -> int:
    provider = host.provider("password")
    if not provider.state()["set"]:
        raise Refused("bad_request", "set a password first: actl web login add password")
    codes = provider.add_totp(*_new_authenticator(host))
    host.note("add", method="totp")
    return host.done(
        {"subject": "owner", "recovery": codes},
        "Authenticator code is on.",
        *_recovery_lines(codes),
    )


def _add_identity(host: _Host) -> int:
    args = host.args
    provider_id = "tailscale" if args.what == "tailscale" else args.provider
    if provider_id in OWN:
        raise Refused("bad_request", f"{provider_id} is not a provider of identities")
    provider = host.provider(provider_id)
    subject, label = args.subject, args.label
    if args.what == "tailscale" and args.me:
        try:
            found = provider.me()
        except TailscaleError as error:
            raise Refused("unsupported", f"cannot ask Tailscale ({error.code})") from error
        subject, label = found.subject, label or found.label
    if not subject or len(subject) > SUBJECT_MAX or not subject.isprintable():
        raise Refused("bad_request", "that is not a subject")
    if provider_id == "tailscale" and not (subject.isascii() and subject.isdigit()):
        raise Refused("bad_request", "a Tailscale subject is the numeric user id (try --me)")
    label = clean_name(label, 80)
    host.identities.add(provider_id, subject, label=label, by="cli")
    host.note("add", provider=provider_id, subject=subject, label=label)
    shown = f"{subject} ({label})" if label else subject
    lines = [f"{provider.label} user {shown} may now sign in."]
    asks = host.config.get(f"login.{provider_id}.confirm_new_machines", True) is not False
    if provider.kind == "ambient" and asks:
        lines.append("Each new machine asks once for a confirmation, e.g. a code: actl web pair")
    return host.done({"subject": subject}, *lines)


def _alive(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def _plans(host: _Host) -> list[exposure.Plan]:
    """The plan of the configuration and, while a server runs, the same made as strict as what
    that server reports, so that an edited config cannot hide how it is exposed."""
    plan = runtime.plan_for(host.config)
    server = JsonStore(host.paths.state_dir / "web.json").read()
    cls = server.get("exposure")
    if cls not in exposure.CLASSES or not _alive(server.get("pid")):
        return [plan]
    strictest = max(cls, plan.cls, key=exposure.CLASSES.index)
    url = server.get("public_url", plan.public_url) or ""
    return [plan, replace(plan, cls=strictest, public_url=url)]


def _keep_a_method(host: _Host, provider_id: str, subject: str | None, rp_id: str = "") -> None:
    """Refused("last_method") when the server could not start after this removal. `provider_id`
    "totp" is the authenticator code, whose removal signs no device out."""
    host.sessions.sweep()
    now = host.login.enrolled()
    lost = [
        d
        for d in host.sessions.devices()
        if d.role == "owner" and d.method == provider_id and subject in (None, d.subject)
    ]
    change: dict[str, Any] = {"owner_devices": max(0, now.owner_devices - len(lost))}
    counted = counted_as(host.providers.get(provider_id))
    if provider_id == "totp":
        change["totp"] = False
    elif provider_id == "password":
        change |= {"password": False, "totp": False}
    elif provider_id == "passkey":
        left = list(now.passkey_rp_ids)
        if rp_id in left:
            left.remove(rp_id)
        change["passkey_rp_ids"] = tuple(left)
    elif counted is not None:
        change[counted] = max(0, getattr(now, counted) - 1)
    after = replace(now, **change)
    for plan in _plans(host):
        if any(p.code == "no_method" for p in exposure.check(plan, now)):
            continue  # already without one: this removal makes nothing worse
        for problem in exposure.check(plan, after):
            if problem.code == "no_method":
                raise Refused(
                    "last_method",
                    f"refusing: this is the last sign-in method that {WORDS[plan.cls]} accepts;"
                    f" add another first ({' '.join(problem.fix.split())})",
                )


def _remove(host: _Host) -> int:
    args, what, gone = host.args, host.args.what, []
    if what in ("password", "totp"):
        provider = host.provider("password")
        if not provider.state()["set" if what == "password" else "totp"]:
            raise NotFound(f"there is no {what} to remove")
        _keep_a_method(host, what, None)
        if what == "totp":
            provider.remove_totp()
        else:
            gone = host.login.remove("password", "owner", by="cli")
        removed = {"method": what}
    else:
        rp_id = ""
        if what == "passkey":
            rows = [r for r in host.provider("passkey").passkeys() if r["id"] == args.id]
            if len(rows) != 1:
                raise NotFound("no passkey has that id (see: actl web login list)")
            provider_id, subject, rp_id = "passkey", rows[0]["subject"], rows[0]["rp_id"]
        else:
            provider_id = "tailscale" if what == "tailscale" else args.provider
            subject = args.subject
            listed = [(e["provider"], e["subject"]) for e in host.identities.list()["items"]]
            if provider_id in OWN or (provider_id, subject) not in listed:
                raise NotFound("that identity is not listed (see: actl web login list)")
        _keep_a_method(host, provider_id, subject, rp_id)
        if provider_id in host.providers:
            gone = host.login.remove(provider_id, subject, by="cli")
        else:  # its plugin is gone; the listing and its devices still go
            host.identities.remove(provider_id, subject)
            gone = host.sign_out(provider_id, subject)
        removed = {"provider": provider_id, "subject": subject}
    host.note("remove", **removed, signed_out=len(gone))
    lines = ["Removed."] + ([f"{len(gone)} devices were signed out."] if gone else [])
    return host.done({"removed": True, "signed_out": to_dict(gone)}, *lines)


def _recovery(host: _Host) -> int:
    codes = host.provider("password").new_recovery_codes()
    host.note("recovery")
    return host.done({"recovery": codes}, *_recovery_lines(codes))


def _unblock(host: _Host) -> int:
    args = host.args
    if args.all == bool(args.provider) or (args.provider and not args.hint):
        raise Refused("bad_request", "name PROVIDER and HINT, or use --all")
    blocked = [
        (e["provider"], e["device_hint"])
        for e in host.identities.list()["blocked"]
        if args.all or (e["provider"], e["device_hint"]) == (args.provider, args.hint)
    ]
    if not blocked and not args.all:
        raise NotFound("that device is not blocked (see: actl web login list)")
    for provider_id, hint in blocked:
        host.identities.unblock(provider_id, hint)
        host.note("unblock", provider=provider_id, device_hint=hint)
    return host.done({"unblocked": len(blocked)}, f"Allowed again: {len(blocked)}")


def _forget(host: _Host) -> int:
    gone = host.login.forget_machine(host.args.provider, host.args.hint, by="cli")
    lines = ["Forgotten: the next sign-in from that machine has to be confirmed."]
    lines += [f"{len(gone)} devices were signed out."] if gone else []
    return host.done({"forgotten": True, "signed_out": to_dict(gone)}, *lines)


def _code(host: _Host) -> int:
    code, expires = host.stepup.new_code()
    host.note("code")
    return host.done(
        {"code": code, "expires_at": expires},
        f"Code: {code}   (works once in the next 5 minutes, on any of your signed-in devices)",
    )


def _try(host: _Host) -> int:
    """The first sign-in with a method: it is refused, which tells the owner's id there."""
    provider_id = host.args.provider
    if provider_id in OWN:
        raise Refused("bad_request", f"{provider_id} needs no trial; see: actl web login --help")
    provider = host.provider(provider_id)
    if not configured(provider):
        raise Refused("unsupported", f"the settings of {provider_id} do not work yet")
    if any(e["provider"] == provider_id for e in host.identities.list()["items"]):
        raise Refused("bad_request", f"{provider_id} has a listed identity: its button shows")
    until = host.identities.offer(provider_id, TRY_S)
    host.note("try", provider=provider_id)
    return host.done(
        {"provider": provider_id, "until": iso(until)},
        f"The login page shows {_shown(provider.label)} for 10 minutes. Nobody is let in by it.",
        "Sign in there once: it is refused, and the audit file"
        f" ({host.paths.auth_dir / 'audit.jsonl'}) says who it was (subject).",
        f"If that was you: actl web login add identity {provider_id} SUBJECT",
    )


def _shown(value: object) -> str:
    """One printable line: names and labels come from browsers and identity providers."""
    return clean_name(str(value or ""), 200)


def _list(host: _Host) -> int:
    passkeys = host.providers["passkey"].passkeys() if "passkey" in host.providers else []
    password, listed = host.provider("password").state(), host.identities.list()
    identities = [e for e in listed["items"] if e["provider"] not in OWN]
    try:
        plan = _plans(host)[-1]
        at = ", ".join(spec.address for spec in plan.listeners)
        where = {"class": plan.cls, "public_url": plan.public_url}
        url = f"{plan.public_url} via " if plan.public_url else ""
        exposed = f"{plan.cls} ({url}{at})"
    except ActlError as error:  # a broken config must not hide the methods
        where, exposed = {"class": "unknown", "error": str(error)}, f"unknown ({error})"
    second = "off"
    if password["totp"]:
        second = f"on, {password['recovery_left']} recovery codes left"
    keys = [
        f"{row['id']}  {_shown(row.get('label')):<12} for {_shown(row.get('rp_id'))}  added"
        f" {str(row.get('created'))[:10]}  last used {str(row.get('last_used') or 'never')[:10]}"
        for row in passkeys
    ]
    known = [
        "  ".join(map(_shown, (e["provider"], e["subject"], e.get("label")))).rstrip()
        for e in identities
    ]
    blocked = [
        f"{e['provider']}  {_shown(e['device_hint'])}  {_shown(e.get('label'))}".rstrip()
        + f" (blocked {e['at'][:10]})"
        for e in listed["blocked"]
    ]
    lines = [f"Exposure: {exposed}", *_section("Passkeys", keys)]
    lines.append(
        f"Password: {f'on, authenticator code {second}' if password['set'] else 'not set'}"
    )
    machines = [
        "  ".join(map(_shown, (e["provider"], e["device_hint"], e.get("label")))).rstrip()
        for e in listed["machines"]
    ]
    lines += [*_section("Identities", known), *_section("Confirmed machines", machines)]
    lines += _section("Blocked devices", blocked)
    lines.append("Pairing: always available (actl web pair)")
    data = {"exposure": where, "passkeys": passkeys, "password": password}
    data |= {"identities": identities, "machines": listed["machines"]}
    return host.done({**data, "blocked": listed["blocked"]}, *lines)


def _section(title: str, rows: list[str]) -> list[str]:
    return [f"{title}:", *(f"  {row}" for row in rows)] if rows else [f"{title}: none"]
